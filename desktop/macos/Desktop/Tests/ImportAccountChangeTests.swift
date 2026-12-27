import XCTest

@testable import Omi_Computer

/// Has one open task and accepts every write.
private final class ImportBackendStub: URLProtocol, @unchecked Sendable {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _writes: [String] = []

  static var writes: [String] { lock.withLock { _writes } }
  static func reset() { lock.withLock { _writes = [] } }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    guard let url = request.url else { return }
    var status = 200
    var body = #"{"detail":"not found"}"#
    if request.httpMethod == "POST" {
      Self.lock.withLock { Self._writes.append(url.path) }
      body = "{}"
    } else if url.path == "/v1/action-items" {
      body = """
        {"action_items":[{"id":"t-1","description":"Alice's task","completed":false,\
        "created_at":"2026-04-07T14:00:00Z"}],"has_more":false}
        """
    } else {
      status = 404
    }
    guard let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data(body.utf8))
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}
}

/// What is read for one account is never saved into the next one.
@MainActor
final class ImportAccountChangeTests: XCTestCase {
  private var owner: RuntimeOwnerAuthorityTestFixture?
  private var api = APIClient(session: .shared)

  override func setUp() async throws {
    owner = RuntimeOwnerAuthorityTestFixture()
    await owner?.establish(authOwnerID: "import-alice")
    setenv("OMI_PYTHON_API_URL", "https://import-account-change.test/", 1)
    ImportBackendStub.reset()
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [ImportBackendStub.self]
    api = APIClient(session: URLSession(configuration: config))
    await api.setTestAuthHeader("Bearer test-token")
  }

  override func tearDown() async throws {
    unsetenv("OMI_PYTHON_API_URL")
    await owner?.restore()
  }

  func testImportIsSavedForTheAccountThatStartedIt() async throws {
    let runner = ConnectorImportRunner()
    await runImport(runner) {}
    XCTAssertEqual(ImportBackendStub.writes, ["/v3/memory-imports/batch"])
    XCTAssertEqual(runner.runs["email"]?.phase, .succeeded)
  }

  func testImportReadForOneAccountIsNotSavedOrShownForTheNext() async throws {
    let runner = ConnectorImportRunner()
    let suite = "import-account-change-\(UUID().uuidString)"
    let settings = try XCTUnwrap(UserDefaults(suiteName: suite))
    defer { settings.removePersistentDomain(forName: suite) }
    let status = ImportConnectorStatusStore(defaults: settings)

    await runImport(runner, status: status) { [owner] in await owner?.establish(authOwnerID: "import-bob") }

    XCTAssertEqual(ImportBackendStub.writes, [], "Alice's emails must not leave as Bob")
    XCTAssertNil(runner.runs["email"], "Bob is not shown Alice's import")
    XCTAssertEqual(
      settings.persistentDomain(forName: suite)?.count ?? 0, 0, "Bob's Gmail is not marked as imported")
  }

  func testImportDoesNotStartWhileTheAccountIsChanging() async {
    let runner = ConnectorImportRunner()
    let task = await RuntimeOwnerIdentity.withEffectiveOwnerTransitionForTests {
      runner.start(connectorID: "email", progressTitle: "", progressDetail: "") { _ in .success(message: "") }
    }
    XCTAssertNil(task)
    XCTAssertTrue(runner.runs.isEmpty)
  }

  func testAccountChangeEndsARunningImportAtOnce() async {
    var events: [String] = []
    AnalyticsManager.shared.setIntegrationConnectTelemetryCaptureForTests { name, _ in events.append(name) }
    defer { AnalyticsManager.shared.setIntegrationConnectTelemetryCaptureForTests(nil) }
    let runner = ConnectorImportRunner()
    let waiting = expectation(description: "waiting for a sign-in in the browser")
    let (never, hold) = AsyncStream<Void>.makeStream()
    var wasCancelled = false
    let alices = runner.start(connectorID: "x", progressTitle: "", progressDetail: "") { _ in
      waiting.fulfill()
      for await _ in never {}
      wasCancelled = Task.isCancelled
      return .failure(message: "Alice's import")
    }
    await fulfillment(of: [waiting], timeout: 5)

    await owner?.establish(authOwnerID: "import-bob")
    NotificationCenter.default.post(name: .runtimeOwnerDidChange, object: nil)

    XCTAssertTrue(runner.runs.isEmpty, "Alice's progress leaves the screen at once")
    let bobs = runner.start(connectorID: "x", progressTitle: "", progressDetail: "") { _ in .success(message: "Bob's") }
    XCTAssertNotNil(bobs, "the connector is free for Bob")
    await bobs?.value
    hold.finish()
    await alices?.value
    XCTAssertTrue(wasCancelled)
    XCTAssertEqual(runner.runs["x"]?.statusMessage, "Bob's")
    XCTAssertEqual(
      events, ["Integration Connect Attempted", "Integration Connect Attempted", "Integration Connect Succeeded"],
      "no end event for Alice's import")
  }

  func testGoalDrawnFromOneAccountIsNotCreatedInTheNext() async {
    let owner = self.owner
    let goals = GoalsAIService(api: api) {
      await owner?.establish(authOwnerID: "import-bob")
      return """
        {"suggested_title":"Finish Alice's task","suggested_description":"","suggested_type":"boolean",\
        "suggested_target":1,"suggested_min":0,"suggested_max":1,"reasoning":"","linked_task_ids":[]}
        """
    }

    do {
      _ = try await goals.generateGoal()
      XCTFail("a goal was created")
    } catch {}

    XCTAssertEqual(ImportBackendStub.writes, [], "Alice's goal must not be created as Bob")
  }

  /// A connector import whose data has been read, with `afterReading` before it is saved.
  private func runImport(
    _ runner: ConnectorImportRunner, status: ImportConnectorStatusStore? = nil,
    afterReading: @escaping @MainActor () async -> Void
  ) async {
    let api = self.api
    await runner.start(connectorID: "email", progressTitle: "", progressDetail: "") { _ in
      await afterReading()
      _ = await OnboardingImportEvidenceService.save(
        [ImportEvidenceBatchItem(title: "Email", snippet: "Alice's email", content: "Alice's email")],
        sourceType: "gmail", logPrefix: "ImportAccountChangeTests", apiClient: api, legacyApiClient: api)
      status?.markSynced(connectorID: "email", sourceCount: 1)
      return .success(message: "Imported 1 email.")
    }?.value
  }
}
