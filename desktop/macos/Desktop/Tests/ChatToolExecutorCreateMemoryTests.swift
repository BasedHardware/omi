import Foundation
import XCTest

@testable import Omi_Computer

extension APIClient {
  fileprivate func setCreateMemoryTestAuthHeader(_ header: String) {
    testAuthHeader = header
  }
}

private final class CreateMemoryRequestCapture: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var captured: URLRequest?
  private nonisolated(unsafe) static var body: Data?
  private nonisolated(unsafe) static var statusCode = 200
  private nonisolated(unsafe) static var requestCount = 0

  static func reset() {
    lock.withLock {
      captured = nil
      body = nil
      statusCode = 200
      requestCount = 0
    }
  }

  static func setStatusCode(_ statusCode: Int) {
    lock.withLock { Self.statusCode = statusCode }
  }

  static func count() -> Int {
    lock.withLock { requestCount }
  }

  static func request() -> URLRequest? {
    lock.withLock { captured }
  }

  static func requestBody() -> Data? {
    lock.withLock { body }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    Self.lock.withLock {
      Self.captured = request
      Self.body = Self.bodyData(from: request)
      Self.requestCount += 1
    }
    guard let url = request.url,
      let response = HTTPURLResponse(
        url: url,
        statusCode: Self.lock.withLock { Self.statusCode },
        httpVersion: nil,
        headerFields: ["Content-Type": "application/json"]
      )
    else {
      client?.urlProtocol(self, didFailWithError: URLError(.badURL))
      return
    }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(
      self,
      didLoad: Data(
        """
        {"id":"memory-1","uid":"create-memory-tool-owner","content":"I prefer tea.","category":"manual","created_at":"2026-08-03T12:00:00Z","updated_at":"2026-08-03T12:00:00Z","layer":"short_term","visibility":"private"}
        """.utf8))
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}

  private static func bodyData(from request: URLRequest) -> Data? {
    if let body = request.httpBody { return body }
    guard let stream = request.httpBodyStream else { return nil }
    stream.open()
    defer { stream.close() }
    var data = Data()
    let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: 4_096)
    defer { buffer.deallocate() }
    while stream.hasBytesAvailable {
      let count = stream.read(buffer, maxLength: 4_096)
      guard count > 0 else { break }
      data.append(buffer, count: count)
    }
    return data.isEmpty ? nil : data
  }
}

private final class CreateMemoryTimeoutCapture: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var requestCount = 0

  static func reset() {
    lock.withLock { requestCount = 0 }
  }

  static func count() -> Int {
    lock.withLock { requestCount }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    Self.lock.withLock { Self.requestCount += 1 }
    client?.urlProtocol(self, didFailWithError: URLError(.timedOut))
  }

  override func stopLoading() {}
}

@MainActor
final class ChatToolExecutorCreateMemoryTests: XCTestCase {
  private var ownerFixture: RuntimeOwnerAuthorityTestFixture?

  override func setUp() async throws {
    ownerFixture = RuntimeOwnerAuthorityTestFixture()
    await ownerFixture?.establish(authOwnerID: "create-memory-tool-owner")
  }

  override func tearDown() async throws {
    await ownerFixture?.restore()
    ownerFixture = nil
  }

  func testMemoryCreationInputTrimsAndBoundsContent() {
    XCTAssertEqual(
      ChatToolExecutor.memoryCreationInput(["content": "  I prefer tea.  "]),
      ChatToolExecutor.MemoryCreationInput(content: "I prefer tea.")
    )
    XCTAssertNil(ChatToolExecutor.memoryCreationInput(["content": " \n\t "]))
    XCTAssertNil(ChatToolExecutor.memoryCreationInput(["content": String(repeating: "a", count: 1001)]))
  }

  func testExplicitIntentIsLimitedToTypedDesktopChat() {
    XCTAssertTrue(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "Please remember that I prefer tea.",
        surfaceKind: "main_chat")
    )
    XCTAssertTrue(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "Remember I prefer tea.",
        surfaceKind: "main_chat")
    )
    XCTAssertTrue(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "Save this as a memory.",
        surfaceKind: "floating_chat")
    )
    XCTAssertFalse(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "I prefer tea.",
        surfaceKind: "main_chat")
    )
    XCTAssertFalse(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "Please remember that I prefer tea.",
        surfaceKind: "realtime_voice")
    )
    XCTAssertFalse(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "Please do not remember this.",
        surfaceKind: "main_chat")
    )
    XCTAssertFalse(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "Do you remember that I prefer tea?",
        surfaceKind: "main_chat")
    )
  }

  func testRuntimeClockPreambleDoesNotMaskExplicitMemorySaveIntent() {
    let preamble = "# Current Time\n2026-09-16T17:58:58+07:00 (Asia/Ho_Chi_Minh)\n\n"
    XCTAssertTrue(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: "remember that my favorite color is red",
        surfaceKind: "main_chat"))
    XCTAssertTrue(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: preamble + "remember that my favorite color is red",
        surfaceKind: "main_chat"))
    XCTAssertFalse(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: preamble + "my favorite color is red",
        surfaceKind: "main_chat"))
    XCTAssertFalse(
      ChatToolExecutor.isExplicitMemorySaveIntent(
        userText: preamble,
        surfaceKind: "main_chat"))
  }

  func testMemorySaveIntentCorpusMatchesRuntimePolicy() throws {
    let corpus = try Self.loadMemorySaveIntentCorpus()
    for prompt in corpus.authorized {
      XCTAssertTrue(
        ChatToolExecutor.isExplicitMemorySaveIntent(userText: prompt, surfaceKind: "main_chat"),
        "expected authorized save intent: \(prompt)")
      XCTAssertTrue(
        ChatToolExecutor.isExplicitMemorySaveIntent(userText: prompt, surfaceKind: "floating_chat"),
        "expected authorized floating-chat save intent: \(prompt)")
    }
    for prompt in corpus.unauthorized {
      XCTAssertFalse(
        ChatToolExecutor.isExplicitMemorySaveIntent(userText: prompt, surfaceKind: "main_chat"),
        "expected unauthorized save intent: \(prompt)")
    }
    for entry in corpus.authorizedWithContent {
      XCTAssertTrue(
        ChatToolExecutor.isExplicitMemorySaveIntent(userText: entry.prompt, surfaceKind: "main_chat"),
        "expected authorized save intent: \(entry.prompt)")
      XCTAssertTrue(
        ChatToolExecutor.isMemoryContentGroundedInUserRequest(content: entry.content, userText: entry.prompt),
        "expected '\(entry.content)' to be grounded in: \(entry.prompt)")
    }
    XCTAssertFalse(
      ChatToolExecutor.isMemoryContentGroundedInUserRequest(
        content: "私はコーヒーが嫌いです", userText: "私がナッツアレルギーだと覚えておいて"))
  }

  func testExecutorRejectsInferredMemoryWithoutCallingBackend() async {
    let client = APIClient(session: URLSession(configuration: .ephemeral))
    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "I prefer tea."],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertTrue(result.contains("explicit_user_intent_required"), result)
  }

  func testExecutorRejectsUngroundedMemoryContentWithoutCallingBackend() async {
    let client = APIClient(session: URLSession(configuration: .ephemeral))
    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "David loves coffee."],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Please remember that I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertTrue(result.contains("memory_content_not_user_supplied"), result)
    XCTAssertFalse(
      ChatToolExecutor.isMemoryContentGroundedInUserRequest(
        content: "David loves coffee.",
        userText: "Please remember that I prefer tea."))
  }

  func testExecutorAcceptsRewrittenContentWhenSaveIntentIsPresent() async throws {
    CreateMemoryRequestCapture.reset()
    setenv("OMI_PYTHON_API_URL", "http://create-memory-contract-test:9001", 1)
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      CreateMemoryRequestCapture.reset()
    }
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [CreateMemoryRequestCapture.self]
    let client = APIClient(session: URLSession(configuration: configuration))
    await client.setCreateMemoryTestAuthHeader("Bearer create-memory-tool-owner-token")

    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "I prefer tea."],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Please remember this.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertFalse(result.contains("memory_content_not_user_supplied"), result)
    XCTAssertEqual(CreateMemoryRequestCapture.count(), 1)
    let body = try XCTUnwrap(CreateMemoryRequestCapture.requestBody())
    let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    XCTAssertEqual(payload["content"] as? String, "I prefer tea.")
    XCTAssertTrue(result.contains(#""memory_id":"memory-1""#), result)
  }

  func testExecutorAcceptsParaphrasedProactivityMemory() async throws {
    CreateMemoryRequestCapture.reset()
    setenv("OMI_PYTHON_API_URL", "http://create-memory-contract-test:9001", 1)
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      CreateMemoryRequestCapture.reset()
    }
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [CreateMemoryRequestCapture.self]
    let client = APIClient(session: URLSession(configuration: configuration))
    await client.setCreateMemoryTestAuthHeader("Bearer create-memory-tool-owner-token")

    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "David is currently testing proactivity in Omi"],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Please remember that I am currently testing proactivity in Omi",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertFalse(result.contains("memory_content_not_user_supplied"), result)
    XCTAssertEqual(CreateMemoryRequestCapture.count(), 1)
    let body = try XCTUnwrap(CreateMemoryRequestCapture.requestBody())
    let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    XCTAssertEqual(payload["content"] as? String, "David is currently testing proactivity in Omi")
    XCTAssertTrue(result.contains(#""memory_id":"memory-1""#), result)
  }

  func testExecutorRejectsRealtimeVoiceSurfaceEvenWithSaveIntent() async {
    let client = APIClient(session: URLSession(configuration: .ephemeral))
    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "I prefer tea."],
        thoughtSignature: nil),
      originatingSurfaceRef: .realtimeVoice(chatId: "test"),
      originatingUserText: "Please remember that I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertTrue(result.contains("explicit_user_intent_required"), result)
  }

  func testExecutorRejectsDelegatedFloatingPillEvenWithExplicitText() async {
    let client = APIClient(session: URLSession(configuration: .ephemeral))
    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "I prefer tea."],
        thoughtSignature: nil),
      originatingClientScope: AgentClientScope.floatingPill,
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Remember that I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertTrue(result.contains("explicit_user_intent_required"), result)
  }

  func testMemoryCreationReceiptIncludesExplicitServerLayerOnly() throws {
    let decoder = OmiHTTPTransport.makeDecoder()
    let data = Data(
      """
      {"id":"memory-1","uid":"create-memory-tool-owner","content":"I prefer tea.","category":"manual","created_at":"2026-08-03T12:00:00Z","updated_at":"2026-08-03T12:00:00Z","layer":"short_term","visibility":"private"}
      """.utf8)
    let memory = try decoder.decode(ServerMemory.self, from: data)
    let receipt = ChatToolExecutor.memoryCreationReceipt(memory)
    let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(receipt.utf8)) as? [String: Any])

    XCTAssertEqual(payload["memory_id"] as? String, "memory-1")
    XCTAssertEqual(payload["layer"] as? String, "short_term")
    XCTAssertTrue((payload["message"] as? String)?.contains("short-term") == true)
  }

  func testExecutorSendsOneOwnerBoundPrivateManualRequest() async throws {
    CreateMemoryRequestCapture.reset()
    setenv("OMI_PYTHON_API_URL", "http://create-memory-contract-test:9001", 1)
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      CreateMemoryRequestCapture.reset()
    }
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [CreateMemoryRequestCapture.self]
    let client = APIClient(session: URLSession(configuration: configuration))
    await client.setCreateMemoryTestAuthHeader("Bearer create-memory-tool-owner-token")

    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "  I prefer tea.  "],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Remember that I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    let request = try XCTUnwrap(CreateMemoryRequestCapture.request())
    XCTAssertEqual(request.httpMethod, "POST")
    XCTAssertEqual(request.url?.path, "/v3/memories")
    XCTAssertEqual(
      request.value(forHTTPHeaderField: "Authorization"),
      "Bearer create-memory-tool-owner-token")
    let body = try XCTUnwrap(CreateMemoryRequestCapture.requestBody())
    let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    XCTAssertEqual(payload["content"] as? String, "I prefer tea.")
    XCTAssertEqual(payload["category"] as? String, "manual")
    XCTAssertEqual(payload["visibility"] as? String, "private")
    XCTAssertEqual(payload["tags"] as? [String], [])
    XCTAssertNil(payload["tier"])
    XCTAssertNil(payload["durability"])
    XCTAssertTrue(result.contains(#""memory_id":"memory-1""#), result)
  }

  func testMemoryWriteDoesNotRetryAfterUnauthorized() async throws {
    CreateMemoryRequestCapture.reset()
    CreateMemoryRequestCapture.setStatusCode(401)
    setenv("OMI_PYTHON_API_URL", "http://create-memory-contract-test:9001", 1)
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      CreateMemoryRequestCapture.reset()
    }
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [CreateMemoryRequestCapture.self]
    let client = APIClient(session: URLSession(configuration: configuration))
    await client.setCreateMemoryTestAuthHeader("Bearer create-memory-tool-owner-token")

    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "I prefer tea."],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Remember that I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertEqual(CreateMemoryRequestCapture.count(), 1)
    XCTAssertTrue(result.contains(#""saved":false"#), result)
  }

  func testMemoryWriteReportsUnknownStatusAfterTransportFailure() async throws {
    CreateMemoryTimeoutCapture.reset()
    setenv("OMI_PYTHON_API_URL", "http://create-memory-timeout-test:9001", 1)
    defer {
      unsetenv("OMI_PYTHON_API_URL")
      CreateMemoryTimeoutCapture.reset()
    }
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [CreateMemoryTimeoutCapture.self]
    let client = APIClient(session: URLSession(configuration: configuration))
    await client.setCreateMemoryTestAuthHeader("Bearer create-memory-tool-owner-token")

    let result = await ChatToolExecutor.execute(
      ToolCall(
        name: "create_memory",
        arguments: ["content": "I prefer tea."],
        thoughtSignature: nil),
      originatingSurfaceRef: .mainChat(chatId: "test"),
      originatingUserText: "Remember that I prefer tea.",
      expectedOwnerID: "create-memory-tool-owner",
      backendAPIClient: client)

    XCTAssertEqual(CreateMemoryTimeoutCapture.count(), 1)
    XCTAssertTrue(result.contains("memory_save_status_unknown"), result)
    XCTAssertFalse(result.contains(#""saved":false"#), result)
  }

  private struct MemorySaveIntentCorpus: Decodable {
    struct Entry: Decodable {
      let prompt: String
      let content: String
    }
    let authorized: [String]
    let unauthorized: [String]
    let authorizedWithContent: [Entry]
  }

  private static func loadMemorySaveIntentCorpus() throws -> MemorySaveIntentCorpus {
    let testFile = URL(fileURLWithPath: #filePath)
    let desktopDir = testFile.deletingLastPathComponent().deletingLastPathComponent()
    let macOSDir = desktopDir.deletingLastPathComponent()
    let url = macOSDir.appendingPathComponent("agent/tests/fixtures/memory-save-intent-corpus.json")
    return try JSONDecoder().decode(MemorySaveIntentCorpus.self, from: Data(contentsOf: url))
  }
}
