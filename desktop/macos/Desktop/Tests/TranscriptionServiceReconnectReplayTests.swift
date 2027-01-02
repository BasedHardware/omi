import Foundation
import XCTest
import os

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
    private func makeService(
      _ log: FrameLog, account: RuntimeOwnerAuthorizationSnapshot? = nil
    ) throws -> TranscriptionService {
      let service = try TranscriptionService(language: "en", mode: .ptt, account: account)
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

    func testSilentSocketReconnectsAfterWallClockMovesBackAnHour() throws {
      let service = try makeService(FrameLog())
      service.connectHookForTesting = {}
      service.start(onSegments: { _ in }, onEvent: { _ in }, onError: { _ in })
      service.handleWebSocketOpen()
      let opened = try XCTUnwrap(service.socketOpenedAt)

      service.checkWatchdog(at: opened + .seconds(60))
      XCTAssertTrue(service.isConnected)
      // At the next tick 90 seconds have elapsed, even if the wall clock now reads
      // 3,510 seconds before open. Only the suspending clock can drive this check.
      service.checkWatchdog(at: opened + .seconds(90))
      XCTAssertFalse(service.isConnected)
      XCTAssertEqual(service.reconnectAttempts, 1)
    }

    func testWatchdogCountsSilenceFromLatestHeartbeat() throws {
      let service = try makeService(FrameLog())
      service.handleWebSocketOpen()
      let opened = try XCTUnwrap(service.socketOpenedAt)
      service.handleMessage(.string("ping"), at: opened + .seconds(30))
      service.checkWatchdog(at: opened + .seconds(90))
      XCTAssertTrue(service.isConnected)
      service.checkWatchdog(at: opened + .seconds(120))
      XCTAssertFalse(service.isConnected)
    }

    func testFailedHandshakesExhaustRetriesAndLeaveAudioForFallback() throws {
      let service = try makeService(FrameLog())
      service.connectHookForTesting = {}
      var errors = 0
      service.start(onSegments: { _ in }, onEvent: { _ in }, onError: { _ in errors += 1 })
      service.reconnectAttempts = 5
      service.handleWebSocketOpen()
      XCTAssertEqual(service.reconnectAttempts, 5)
      service.socketOpenedAt = .now - .seconds(120)
      service.handleDisconnection()
      XCTAssertEqual(service.reconnectAttempts, 1)
      for _ in 1...TranscriptionService.maxReconnectAttempts {
        service.cleanupAndReconnect()
      }
      XCTAssertEqual(service.reconnectAttempts, TranscriptionService.maxReconnectAttempts)
      XCTAssertEqual(errors, 1)
      service.sendAudio(chunk(1))
      XCTAssertEqual(service.stop(), chunk(1))
    }

    func testDropsEveryNinetySecondsForTwoHoursKeepRecording() async throws {
      let log = FrameLog()
      let service = try makeService(log)
      let calls = Calls()
      service.reconnectDelayOverrideForTesting = 0
      service.connectHookForTesting = { @Sendable in calls.connects += 1 }
      service.start(onSegments: { _ in }, onEvent: { _ in }, onError: { @Sendable _ in calls.errors += 1 })
      let drops = 2 * 60 * 60 / 90
      for drop in 1...drops {
        service.handleWebSocketOpen()
        // Simulate a full interval on this socket, including its successful sends.
        service.sendCompletionQueueForTesting.sync {}
        service.socketOpenedAt = .now - .seconds(90)
        service.handleDisconnection()
        service.sendAudio(chunk(drop))
        await service.reconnectTaskForTesting?.value
        XCTAssertEqual(calls.connects, drop + 1)
        XCTAssertEqual(service.reconnectAttempts, min(drop, TranscriptionService.maxReconnectAttempts))
        XCTAssertTrue(service.shouldReconnect)
        XCTAssertEqual(calls.errors, 0)
      }
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(1..<(drops + 1)))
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

    // MARK: - The account changes during an outage

    /// Written by the service's reconnect task, read after that task ends.
    private final class Calls: @unchecked Sendable {
      var connects = 0
      var errors = 0
    }

    @MainActor
    func testAudioHeldThroughAnOutageIsNeverSentOnceItsAccountLeft() async throws {
      let owners = RuntimeOwnerAuthorityTestFixture()
      await owners.establish(authOwnerID: "alice")
      let log = FrameLog()
      let service = try makeService(log, account: XCTUnwrap(RecordingOwnerScope.session))
      service.reconnectDelayOverrideForTesting = 0.05
      let calls = Calls()
      service.connectHookForTesting = { @Sendable in calls.connects += 1 }
      service.start(onSegments: { _ in }, onEvent: { _ in }, onError: { @Sendable _ in calls.errors += 1 })
      XCTAssertEqual(calls.connects, 1)
      service.handleWebSocketOpen()
      service.sendAudio(chunk(0))
      service.handleDisconnection()
      let reconnect = service.reconnectTaskForTesting
      for i in 1..<5 { service.sendAudio(chunk(i)) }

      await owners.establish(authOwnerID: "bob")
      await reconnect?.value

      XCTAssertEqual(calls.connects, 1, "no reconnect as Bob")
      XCTAssertFalse(service.shouldReconnect, "an account change is final")
      XCTAssertEqual(calls.errors, 1)
      service.shouldReconnect = true
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunk(0), "Bob gets none of what Alice said")
      await owners.restore()
    }

    /// The socket was opening while the account changed.
    @MainActor
    func testASocketThatOpensAfterItsAccountLeftSendsNothing() async throws {
      let owners = RuntimeOwnerAuthorityTestFixture()
      await owners.establish(authOwnerID: "alice")
      let log = FrameLog()
      let service = try makeService(log, account: XCTUnwrap(RecordingOwnerScope.session))
      service.shouldReconnect = true
      for i in 0..<4 { service.sendAudio(chunk(i)) }

      await owners.establish(authOwnerID: "bob")
      service.handleWebSocketOpen()

      XCTAssertFalse(service.isConnected)
      XCTAssertEqual(log.frames, [])
      XCTAssertEqual(service.stop(), Data(), "nothing is left to hand to another recording")
      await owners.restore()
    }

    @MainActor
    func testASocketFailureAfterTheAccountLeftUsesNoReconnectTries() async throws {
      let owners = RuntimeOwnerAuthorityTestFixture()
      await owners.establish(authOwnerID: "alice")
      let account = try XCTUnwrap(RecordingOwnerScope.session)
      let opening = try makeService(FrameLog(), account: account)
      let connected = try makeService(FrameLog(), account: account)
      opening.shouldReconnect = true
      connected.shouldReconnect = true
      connected.handleWebSocketOpen()
      XCTAssertTrue(connected.isConnected)

      await owners.establish(authOwnerID: "bob")
      opening.cleanupAndReconnect()
      connected.handleDisconnection()

      for service in [opening, connected] {
        XCTAssertEqual(service.reconnectAttempts, 0)
        XCTAssertNil(service.reconnectTaskForTesting)
        XCTAssertFalse(service.shouldReconnect)
        XCTAssertFalse(service.isConnected)
      }
      await owners.restore()
    }

    /// An offline refresh is tried again, but not once the account it was for has left.
    @MainActor
    func testATokenRefreshThatFailsWhileTheAccountChangesIsNotTriedAgain() async throws {
      let owners = RuntimeOwnerAuthorityTestFixture()
      await owners.establish(authOwnerID: "alice")
      let service = try makeService(FrameLog(), account: XCTUnwrap(RecordingOwnerScope.session))
      service.reconnectDelayOverrideForTesting = 0
      service.authHeaderForTesting = {
        await owners.establish(authOwnerID: "bob")
        throw URLError(.notConnectedToInternet)
      }
      let ended = expectation(description: "the recording's connection ends for good")
      service.start(
        onSegments: { _ in }, onEvent: { _ in },
        onError: { error in
          guard case AuthError.userChangedDuringRequest = error else { return XCTFail("\(error)") }
          ended.fulfill()
        })
      service.sendAudio(chunk(0))
      await fulfillment(of: [ended], timeout: 10)

      XCTAssertEqual(service.reconnectAttempts, 0, "none of the reconnect tries is used")
      XCTAssertFalse(service.shouldReconnect)
      XCTAssertEqual(service.stop(), Data(), "nothing is left to hand to another recording")
      await owners.restore()
    }

    @MainActor
    func testExpiredSignInHandsHeldAudioToTheOnDeviceFallback() async throws {
      try await checkHeldAudio(after: .notSignedIn, expected: chunk(1))
    }

    @MainActor
    func testChangedUserDiscardsHeldAudioBeforeTheFallback() async throws {
      try await checkHeldAudio(after: .userChangedDuringRequest, expected: Data())
    }

    @MainActor
    private func checkHeldAudio(after refusal: AuthError, expected: Data) async throws {
      let owners = RuntimeOwnerAuthorityTestFixture()
      await owners.establish(authOwnerID: "alice")
      let log = FrameLog()
      let service = try makeService(log, account: XCTUnwrap(RecordingOwnerScope.session))
      service.authHeaderForTesting = { throw refusal }
      let ended = expectation(description: "the connection failed")
      let unsent = OSAllocatedUnfairLock(initialState: Data())
      service.start(
        onSegments: { _ in }, onEvent: { _ in },
        onError: { _ in
          // The same handoff used by handleCloudSTTReconnectFailure.
          let audio = service.stop()
          unsent.withLock { $0 = audio }
          ended.fulfill()
        })
      service.sendAudio(chunk(1))
      await fulfillment(of: [ended], timeout: 10)
      XCTAssertEqual(unsent.withLock { $0 }, expected)

      await owners.establish(authOwnerID: "bob")
      service.handleWebSocketOpen()
      XCTAssertTrue(log.bytes.isEmpty)
      XCTAssertTrue(service.stop().isEmpty)
      await owners.restore()
    }

    func testOutageLongerThanCapDropsOnlyTheOldestAudio() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      let keptChunks = TranscriptionService.maxPendingAudioBytes / 3200
      let chunkCount = keptChunks + 100  // 10 s past the cap
      for i in 0..<chunkCount { service.sendAudio(chunk(i)) }

      service.handleWebSocketOpen()

      XCTAssertEqual(log.bytes.count, TranscriptionService.maxPendingAudioBytes)
      XCTAssertEqual(
        log.bytes, chunks((chunkCount - keptChunks)..<chunkCount),
        "only the oldest chunks are dropped; the rest stay in order")
    }

    func testReplayBufferHoldsTheWholeReconnectWindow() throws {
      let backoff = (1...TranscriptionService.maxReconnectAttempts)
        .reduce(0) { $0 + TranscriptionService.reconnectBackoff(attempt: $1) }
      XCTAssertEqual(backoff, 222)
      XCTAssertEqual(TranscriptionService.reconnectWindow, 332, "222 s of backoff and 11 connects of 10 s")
      XCTAssertEqual(TranscriptionService.maxPendingAudioBytes, 10_624_000)

      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      let outage = Int(TranscriptionService.reconnectWindow) * 10
      for i in 0..<outage { service.sendAudio(chunk(i)) }
      service.handleWebSocketOpen()

      XCTAssertEqual(log.bytes, chunks(0..<outage), "nothing is dropped before the retries run out")
    }

    // MARK: - Capture before connect

    /// An ambient recording's service, as `AppState.startTranscription` starts it.
    private func startWaitingForAudio(_ service: TranscriptionService, _ calls: Calls) {
      service.connectHookForTesting = { @Sendable in calls.connects += 1 }
      service.reconnectDelayOverrideForTesting = 60
      service.start(connectOnFirstAudio: true, onSegments: { _ in }, onEvent: { _ in })
    }

    @MainActor
    func testNoAudioNeverConnects() async throws {
      let service = try makeService(FrameLog())
      let calls = Calls()
      startWaitingForAudio(service, calls)
      service.sendAudio(Data())
      await Task.yield()
      XCTAssertEqual(calls.connects, 0)
      XCTAssertEqual(service.stop(), Data())
    }

    @MainActor
    func testFirstAudioConnectsOnceAndOfflineAudioIsKept() async throws {
      let log = FrameLog()
      let service = try makeService(log)
      let calls = Calls()
      let connected = expectation(description: "first audio opens the socket")
      startWaitingForAudio(service, calls)
      service.connectHookForTesting = { @Sendable in
        calls.connects += 1
        connected.fulfill()
      }
      for i in 0..<50 { service.sendAudio(chunk(i)) }
      await fulfillment(of: [connected], timeout: 5)
      for i in 50..<100 { service.sendAudio(chunk(i)) }
      await Task.yield()
      XCTAssertEqual(calls.connects, 1, "later audio waits for the same connection")
      XCTAssertTrue(log.frames.isEmpty)

      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(0..<100), "the opening words are sent first")
    }

    @MainActor
    func testStopBeforeTheFirstConnectKeepsTheSocketClosed() async throws {
      let service = try makeService(FrameLog())
      let calls = Calls()
      startWaitingForAudio(service, calls)
      service.sendAudio(chunk(0))
      XCTAssertEqual(service.stop(), chunk(0))
      await Task.yield()
      XCTAssertEqual(calls.connects, 0)
    }

    func testHandedOverAudioConnectsAtOnce() throws {
      let service = try makeService(FrameLog())
      let calls = Calls()
      service.enqueueReplayPrefix(chunk(0))
      startWaitingForAudio(service, calls)
      XCTAssertEqual(calls.connects, 1)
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

    func testFullRotationPrefixLosesOnlyOldestChunkDuringReconnect() throws {
      let log = FrameLog()
      let service = try makeService(log)
      let count = TranscriptionService.maxPendingAudioBytes / 3200
      service.enqueueReplayPrefix(chunks(0..<count))
      service.shouldReconnect = true
      service.sendAudio(chunk(count))
      service.handleWebSocketOpen()

      XCTAssertEqual(log.bytes, chunks(1..<(count + 1)))
    }

    func testRotationPrefixReplaysInBoundedFrames() throws {
      let log = FrameLog()
      let service = try makeService(log)
      let prefix = chunks(0..<25)
      service.enqueueReplayPrefix(prefix)
      service.shouldReconnect = true
      service.sendAudio(chunks(25..<46))  // mixer catching up after a source stall
      service.handleWebSocketOpen()

      XCTAssertEqual(log.bytes, chunks(0..<46))
      XCTAssertTrue(log.frames.allSatisfy { $0.count <= 32_000 })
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

    func testOfflineTokenRefreshKeepsReconnectingInsteadOfEndingTheRecording() async throws {
      let service = try makeService(FrameLog())
      service.reconnectDelayOverrideForTesting = 0
      let retried = expectation(description: "connect is tried again after an offline token refresh")
      let ended = expectation(description: "the last attempt has ended")
      let (thirdAttempt, release) = AsyncStream<Void>.makeStream()
      let attempts = OSAllocatedUnfairLock(initialState: 0)
      service.authHeaderForTesting = {
        let attempt = attempts.withLock { count in
          count += 1
          return count
        }
        if attempt == 3 {
          retried.fulfill()
          for await _ in thirdAttempt {}
          ended.fulfill()
        }
        throw URLError(.notConnectedToInternet)
      }
      service.start(
        onSegments: { _ in }, onEvent: { _ in },
        onError: { XCTFail("an outage inside the reconnect budget ended the recording: \($0)") })
      await fulfillment(of: [retried], timeout: 10)
      XCTAssertEqual(service.reconnectAttempts, 2)

      // Stop before the held attempt fails: a stopped service schedules no other one. With no delay
      // the loop would otherwise use up its budget and report the error here or in the next test.
      service.stop(discardBufferedAudio: true)
      release.finish()
      await fulfillment(of: [ended], timeout: 10)
    }

    func testSignedOutOrChangedAccountFailsAtOnce() async throws {
      for refusal in [AuthError.notSignedIn, .userChangedDuringRequest] {
        let service = try makeService(FrameLog())
        let failed = expectation(description: "\(refusal) is surfaced")
        service.authHeaderForTesting = { throw refusal }
        service.start(onSegments: { _ in }, onEvent: { _ in }, onError: { _ in failed.fulfill() })
        await fulfillment(of: [failed], timeout: 10)
        XCTAssertEqual(service.reconnectAttempts, 0)
      }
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
