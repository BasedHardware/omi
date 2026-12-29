import Foundation
import XCTest
import os

@testable import Omi_Computer

/// Pictures Omi sends on its own stop as soon as screen capture is off, including ones already asked for.
final class BackgroundScreenUploadTests: XCTestCase {
  private final class Wire: Sendable {
    private struct State {
      var captureOn: Bool
      var sent: [String] = []
      var refusals: [[String: String]] = []
    }
    private let state: OSAllocatedUnfairLock<State>

    init(captureOn: Bool) { state = OSAllocatedUnfairLock(initialState: State(captureOn: captureOn)) }

    var captureOn: Bool { state.withLock { $0.captureOn } }
    var sent: [String] { state.withLock { $0.sent } }
    var refusals: [[String: String]] { state.withLock { $0.refusals } }
    func switchOff() { state.withLock { $0.captureOn = false } }

    func answer(_ request: URLRequest, status: Int = 200) throws -> (Data, URLResponse) {
      let url = try XCTUnwrap(request.url)
      let body = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
      let refusal = ["state", "terminal_reason"].reduce(into: [String: String]()) { $0[$1] = body?[$1] as? String }
      state.withLock {
        $0.sent.append(url.pathComponents.suffix(2).joined(separator: "/"))
        if url.lastPathComponent == "state" { $0.refusals.append(refusal) }
      }
      let response = HTTPURLResponse(
        url: url, statusCode: status, httpVersion: nil, headerFields: ["X-Omi-Retryable": "true"])
      return (Data(), try XCTUnwrap(response))
    }
  }

  private func deliver(
    _ states: [String], over wire: Wire, whileReading: @escaping @Sendable () -> Void = {},
    afterUpload: @escaping @Sendable () -> Void = {}
  ) async throws -> Bool {
    let rows = states.enumerated().map { index, state in
      """
      {"account_generation":1,"conversation_id":"c","device_id":"d","expires_at":"2026-12-30T00:00:00Z",
       "request_id":"\(index)","screenshot_id":"\(index)","state":"\(state)"}
      """
    }
    let requests = try JSONDecoder().decode(
      [OmiAPI.FrameRequestDelivery].self, from: Data("[\(rows.joined(separator: ","))]".utf8))
    return await ScreenActivitySyncService.shared.uploadAndPromoteFrameRequests(
      requests, deviceID: "d", accountGeneration: 1, headers: [:], baseURL: "https://frames.test/",
      uploadAllowed: { wire.captureOn },
      loadPixels: { _ in
        whileReading()
        return Data([1])
      },
      send: { request in
        let answer = try wire.answer(request)
        if request.url?.lastPathComponent == "upload" { afterUpload() }
        return answer
      })
  }

  private let refusal = ["state": "cancelled", "terminal_reason": "screen_capture_off"]

  func testRequestedFramesAreSentWhileCaptureIsOn() async throws {
    let wire = Wire(captureOn: true)
    let delivered = try await deliver(["claimed", "uploaded"], over: wire)
    XCTAssertTrue(delivered)
    XCTAssertEqual(wire.sent, ["0/upload", "0/promote", "1/promote"])
  }

  func testRequestedFramesAreRefusedOnceCaptureIsOff() async throws {
    let wire = Wire(captureOn: false)
    let delivered = try await deliver(
      ["requested", "claimed", "uploaded"], over: wire,
      whileReading: { XCTFail("a picture is not even read once capture is off") })
    XCTAssertTrue(delivered)
    XCTAssertEqual(wire.sent, ["0/state", "1/state"], "no picture leaves, and the server stops waiting")
    XCTAssertEqual(wire.refusals, [refusal, refusal])
  }

  func testCaptureGoingOffWhileAFrameIsReadKeepsItHere() async throws {
    let wire = Wire(captureOn: true)
    _ = try await deliver(["claimed", "claimed"], over: wire, whileReading: { wire.switchOff() })
    XCTAssertEqual(wire.sent, ["0/state", "1/state"])
    XCTAssertEqual(wire.refusals, [refusal, refusal])
  }

  func testCaptureGoingOffBetweenFramesStopsTheRest() async throws {
    let wire = Wire(captureOn: true)
    _ = try await deliver(["claimed", "claimed"], over: wire, afterUpload: { wire.switchOff() })
    XCTAssertEqual(wire.sent, ["0/upload", "1/state"])
  }

  /// A model service that is overloaded, so every attempt asks to be repeated.
  private func ask(over wire: Wire, afterSend: @escaping @Sendable () -> Void = {}) async throws -> String {
    let client = try GeminiClient(
      lane: .suggestions, workload: .maintenance,
      toolLoopTransport: GeminiToolLoopTransport(
        admit: {}, authHeader: { _ in "Bearer synthetic" },
        send: { request in
          defer { afterSend() }
          return try wire.answer(request, status: 503)
        }),
      imageUploadAllowed: { wire.captureOn })
    return try await client.sendRequest(
      prompt: "p", imageData: Data([1]), systemPrompt: "s",
      responseSchema: .init(type: "object", properties: [:], required: []))
  }

  func testAPictureIsNotSentToTheModelWhileCaptureIsOff() async throws {
    let wire = Wire(captureOn: false)
    await assertCancelled { try await self.ask(over: wire) }
    XCTAssertEqual(wire.sent, [])
  }

  func testAFailedPictureRequestIsNotRepeatedOnceCaptureIsOff() async throws {
    let wire = Wire(captureOn: true)
    await assertCancelled { try await self.ask(over: wire, afterSend: { wire.switchOff() }) }
    XCTAssertEqual(wire.sent.count, 1, "the 2 and 8 second retries must not send the picture again")
  }

  func testStoppingSuggestionsEndsTheRequestInFlight() async throws {
    let assistant = try SuggestionAssistant()
    let started = expectation(description: "request started")
    let request = Task {
      try await assistant.untilStopped {
        started.fulfill()
        for await _ in AsyncStream<Void>.makeStream().stream {}
        try Task.checkCancellation()
        return "late"
      }
    }
    await fulfillment(of: [started], timeout: 5)
    await assistant.stop()
    await assertCancelled { try await request.value }
  }

  private func assertCancelled(
    _ operation: () async throws -> String, file: StaticString = #filePath, line: UInt = #line
  ) async {
    do {
      _ = try await operation()
      XCTFail("expected a cancelled request", file: file, line: line)
    } catch {
      XCTAssertTrue(error is CancellationError, "\(error)", file: file, line: line)
    }
  }
}
