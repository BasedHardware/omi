import AppKit
import Foundation
import SwiftUI
import XCTest

@testable import Omi_Computer

#if DEBUG
  // omi-release-compile: these suites drive DEBUG-only test seams.

  /// Locked-PTT omni STT: audio captured before the relay service exists is buffered in
  /// `omniPreconnectBuffer`. A stalled auth fetch during a long locked hold must not grow it
  /// without bound; it keeps the newest audio under the same 120 s cap as the relay.
  @MainActor
  final class OmniPreconnectBufferCapTests: XCTestCase {
    override func tearDown() async throws {
      PushToTalkManager.shared.testingClearOmniPreconnectBuffer()
      try await super.tearDown()
    }

    func testPreconnectBufferDropsOldestPastCap() throws {
      let manager = PushToTalkManager.shared
      manager.testingClearOmniPreconnectBuffer()
      let cap = PushToTalkManager.maxOmniPreconnectBufferBytes
      XCTAssertEqual(cap, 3_840_000)
      let chunkBytes = 32_000  // 1 s of 16 kHz s16le
      let chunkCount = cap / chunkBytes + 30
      for index in 0..<chunkCount {
        var chunk = Data(count: chunkBytes)
        chunk[0] = UInt8(index & 0xFF)
        chunk[1] = UInt8((index >> 8) & 0xFF)
        manager.testingBufferOmniPreconnectAudio(chunk)
      }

      let state = manager.testingOmniPreconnectBufferState
      XCTAssertEqual(state.bytes, cap)
      XCTAssertEqual(state.bytes, state.chunks.reduce(0) { $0 + $1.count })
      let first = try XCTUnwrap(state.chunks.first)
      XCTAssertEqual(Int(first[0]) | (Int(first[1]) << 8), chunkCount - cap / chunkBytes, "oldest audio dropped")
      let last = try XCTUnwrap(state.chunks.last)
      XCTAssertEqual(Int(last[0]) | (Int(last[1]) << 8), chunkCount - 1, "newest audio kept")

      manager.testingClearOmniPreconnectBuffer()
      XCTAssertEqual(manager.testingOmniPreconnectBufferState.bytes, 0)
    }
  }

  /// `RealtimeHubSession.sendAudio` queues PCM while the socket is not open. That queue is
  /// capped FIFO drop-oldest at the reconnect buffer's 120 s cap.
  @MainActor
  final class RealtimeHubSessionPendingAudioCapTests: XCTestCase {
    private final class NoopDelegate: RealtimeHubSessionDelegate {
      func hubDidConnect(source: RealtimeHubSession) {}
      func hubDidReceiveInputTranscript(
        _ text: String, isFinal: Bool, identity: RealtimeHubEventIdentity?, source: RealtimeHubSession
      ) {}
      func hubDidReceiveAudio(_ pcm24k: Data, identity: RealtimeHubEventIdentity?, source: RealtimeHubSession) {}
      func hubDidEmitText(
        _ text: String, isFinal: Bool, identity: RealtimeHubEventIdentity?, source: RealtimeHubSession
      ) {}
      func hubDidRequestTool(
        name: String, callId: String, argumentsJSON: String,
        identity: RealtimeHubEventIdentity?, source: RealtimeHubSession
      ) {}
      func hubDidFinishTurn(identity: RealtimeHubEventIdentity?, source: RealtimeHubSession) {}
      func hubDidError(_ failure: RealtimeHubTransportFailure, source: RealtimeHubSession) {}
    }

    func testPendingAudioIsCappedWhileSocketIsClosed() async {
      let delegate = NoopDelegate()
      let session = RealtimeHubSession(
        provider: .gemini,
        auth: .byokKey("fixture"),
        instructions: "fixture",
        delegate: delegate)
      let cap = RealtimeHubSession.maxPendingAudioBytes
      XCTAssertEqual(cap, 3_840_000)
      let chunkBytes = 32_000
      let chunkCount = cap / chunkBytes + 50
      for _ in 0..<chunkCount {
        session.sendAudio(Data(count: chunkBytes))
      }

      let snapshot = await session.inputLifecycleSnapshot()
      XCTAssertFalse(snapshot.isOpen)
      XCTAssertEqual(snapshot.pendingAudioBytes, cap)
      XCTAssertEqual(snapshot.pendingAudioChunkCount, cap / chunkBytes)

      session.abandonInputTurn()
      let cleared = await session.inputLifecycleSnapshot()
      XCTAssertEqual(cleared.pendingAudioBytes, 0)
      XCTAssertEqual(cleared.pendingAudioChunkCount, 0)
    }
  }

  /// Overlapping disconnect paths must not stack reconnects, a sleeping reconnect must not
  /// keep the service alive, and a new connection attempt must invalidate the previous
  /// delegate-backed `URLSession` instead of leaking it.
  final class TranscriptionServiceReconnectLeakTests: XCTestCase {
    private final class InvalidationSpy: NSObject, URLSessionDelegate {
      let invalidated: XCTestExpectation
      init(_ invalidated: XCTestExpectation) { self.invalidated = invalidated }
      func urlSession(_ session: URLSession, didBecomeInvalidWithError error: Error?) {
        invalidated.fulfill()
      }
    }

    private final class Counter: @unchecked Sendable {
      private let lock = NSLock()
      private var value = 0
      func increment() { lock.withLock { value += 1 } }
      var count: Int { lock.withLock { value } }
    }

    func testOverlappingReconnectsCancelThePendingOne() throws {
      let service = try TranscriptionService(language: "en", mode: .ptt)
      let connects = Counter()
      service.connectHookForTesting = { connects.increment() }
      service.reconnectDelayOverrideForTesting = 60
      service.start(onSegments: { _ in }, onEvent: { _ in })
      XCTAssertEqual(connects.count, 1)

      service.cleanupAndReconnect()
      let first = try XCTUnwrap(service.reconnectTaskForTesting)
      service.cleanupAndReconnect()
      let second = try XCTUnwrap(service.reconnectTaskForTesting)
      service.cleanupAndReconnect()
      let third = try XCTUnwrap(service.reconnectTaskForTesting)

      XCTAssertTrue(first.isCancelled, "a superseded reconnect is cancelled")
      XCTAssertTrue(second.isCancelled, "a superseded reconnect is cancelled")
      XCTAssertFalse(third.isCancelled, "only the newest reconnect stays scheduled")
      service.stop(discardBufferedAudio: true)
      XCTAssertTrue(third.isCancelled)
      XCTAssertEqual(connects.count, 1)
    }

    func testSleepingReconnectDoesNotRetainService() throws {
      var service: TranscriptionService? = try TranscriptionService(language: "en", mode: .ptt)
      weak let weakService = service
      service?.connectHookForTesting = {}
      service?.reconnectDelayOverrideForTesting = 60
      service?.start(onSegments: { _ in }, onEvent: { _ in })
      service?.cleanupAndReconnect()
      service = nil
      XCTAssertNil(weakService, "a pending reconnect must not keep the service alive")
    }

    func testNewConnectionInvalidatesPreviousSession() throws {
      let service = try TranscriptionService(language: "en", mode: .ptt)
      let url = try XCTUnwrap(URL(string: "ws://127.0.0.1:9/unused"))
      let firstInvalidated = expectation(description: "first session invalidated")

      let first = URLSession(
        configuration: .ephemeral, delegate: InvalidationSpy(firstInvalidated), delegateQueue: nil)
      let firstTask = first.webSocketTask(with: url)
      service.testingReplaceConnection(session: first, task: firstTask, delegate: WebSocketConnectionDelegate())

      let second = URLSession(configuration: .ephemeral)
      service.testingReplaceConnection(
        session: second, task: second.webSocketTask(with: url), delegate: WebSocketConnectionDelegate())

      wait(for: [firstInvalidated], timeout: 5)
      XCTAssertNotEqual(firstTask.state, .running)
      service.stop(discardBufferedAudio: true)
      second.invalidateAndCancel()
    }
  }

  /// Re-entering a window must not stack `didBecomeKeyNotification` observers, and moving
  /// to another window must stop deliveries from the old one.
  @MainActor
  final class ClickThroughObserverTests: XCTestCase {
    func testWindowMovesDoNotStackKeyObservers() {
      let view = ClickThroughHostingView(rootView: EmptyView())
      let windowA = NSWindow(contentRect: .zero, styleMask: [], backing: .buffered, defer: true)
      let windowB = NSWindow(contentRect: .zero, styleMask: [], backing: .buffered, defer: true)
      let container = NSView()
      windowA.contentView = container

      container.addSubview(view)
      view.removeFromSuperview()
      container.addSubview(view)
      NotificationCenter.default.post(name: NSWindow.didBecomeKeyNotification, object: windowA)
      XCTAssertEqual(view.didBecomeKeyDeliveryCountForTesting, 1)

      view.removeFromSuperview()
      windowB.contentView = view
      NotificationCenter.default.post(name: NSWindow.didBecomeKeyNotification, object: windowA)
      XCTAssertEqual(view.didBecomeKeyDeliveryCountForTesting, 1, "old window no longer delivers")
      NotificationCenter.default.post(name: NSWindow.didBecomeKeyNotification, object: windowB)
      XCTAssertEqual(view.didBecomeKeyDeliveryCountForTesting, 2)
    }
  }
#endif
