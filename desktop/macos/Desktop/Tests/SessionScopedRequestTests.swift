import Foundation
import XCTest

@testable import Omi_Computer

/// Answers every request with the next scripted status. With `signingIn` that
/// account is signed in by the time the answer arrives.
private final class SessionScopeURLStub: URLProtocol {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var statuses: [Int] = []
  private nonisolated(unsafe) static var captured: [URLRequest] = []
  private nonisolated(unsafe) static var nextOwner: String?

  static var requests: [URLRequest] { lock.withLock { captured } }

  static func script(_ statuses: [Int] = [], signingIn nextOwner: String? = nil) {
    lock.withLock {
      Self.statuses = statuses
      Self.nextOwner = nextOwner
      captured = []
    }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    let (status, nextOwner) = Self.lock.withLock { () -> (Int, String?) in
      Self.captured.append(request)
      return (Self.statuses.isEmpty ? 200 : Self.statuses.removeFirst(), Self.nextOwner)
    }
    if let nextOwner {
      // omi-test-quality: shared-defaults -- integration: the app reads the signed-in account from standard defaults
      UserDefaults.standard.set(nextOwner, forKey: .authUserId)
    }
    let body = request.url?.path.hasSuffix("/count") == true ? #"{"count":\#(Self.requests.count)}"# : "[]"
    guard let url = request.url,
      let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)
    else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data(body.utf8))
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}
}

/// A request belongs to the account that signed it, from the first attempt to
/// the use of its answer, whether or not its caller named that account.
@MainActor
final class SessionScopedRequestTests: XCTestCase {
  private let fixture = RuntimeOwnerAuthorityTestFixture()
  private let ownerA = "request-owner-a"
  private let ownerB = "request-owner-b"
  private let client: APIClient = {
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [SessionScopeURLStub.self]
    return APIClient(session: URLSession(configuration: config))
  }()

  override func setUp() async throws {
    setenv("OMI_PYTHON_API_URL", "https://session-scope.test/", 1)
    SessionScopeURLStub.script()
    await fixture.establish(authOwnerID: ownerA)
    await client.setTestAuthHeader(bearer(for: ownerA))
  }

  override func tearDown() async throws {
    SessionScopeURLStub.script()
    unsetenv("OMI_PYTHON_API_URL")
    await fixture.restore()
  }

  func testAnAnswerIsDroppedOnceAnotherAccountIsSignedIn() async throws {
    SessionScopeURLStub.script(signingIn: ownerB)
    await assertUserChanged { _ = try await self.client.getGoals() }
    XCTAssertEqual(SessionScopeURLStub.requests.count, 1)
  }

  func testAnAnswerIsDroppedWhileTheAccountIsChanging() async throws {
    var request = URLRequest(url: try XCTUnwrap(URL(string: "https://session-scope.test/")))
    request.setValue(bearer(for: ownerA), forHTTPHeaderField: "Authorization")
    let policy = client.boundToCredentialOwner(.default, of: request)
    XCTAssertNoThrow(try client.validateExpectedOwner(policy))

    let (client, bound, next) = (client, policy, ownerB)
    let wasDropped = try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
      plannedNextOwner: { _, _ in next }, quiesceCapture: {}, quiesceVoice: { _, _ in },
      revokeKernelOwner: { _, _ in }, retargetLocalStorage: { _, _ in }, ownerDidChange: {}
    ) { _ in (try? client.validateExpectedOwner(bound)) == nil }
    XCTAssertTrue(wasDropped)
  }

  func testAModelAnswerIsDroppedOnceItsSessionEnded() async throws {
    let session = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    let request = URLRequest(url: try XCTUnwrap(URL(string: "data:text/plain,answer")))
    let (answer, _) = try await GeminiClient.send(request, for: session)
    XCTAssertEqual(answer, Data("answer".utf8))

    await fixture.establish(authOwnerID: ownerB)
    do {
      _ = try await GeminiClient.send(request, for: session)
      XCTFail("the answer belongs to a session that has ended")
    } catch { XCTAssertTrue(error is CancellationError) }
  }

  func testARejectedRequestIsNotReplayedForAnotherAccount() async throws {
    SessionScopeURLStub.script([401], signingIn: ownerB)
    await assertUserChanged { _ = try await self.client.getConversationsCount() }
    XCTAssertEqual(SessionScopeURLStub.requests.count, 1, "the request ends with its session")
  }

  func testShortCachesAnswerOnlyTheirOwnAccount() async throws {
    let first = try await client.getConversationsCount()
    let repeated = try await client.getConversationsCount()
    XCTAssertEqual(repeated, first)
    _ = try await client.getGoals()
    _ = try await client.getGoals()
    XCTAssertEqual(SessionScopeURLStub.requests.count, 2)

    await fixture.establish(authOwnerID: ownerB)
    await client.setTestAuthHeader(bearer(for: ownerB))
    let next = try await client.getConversationsCount()
    XCTAssertNotEqual(next, first)
    _ = try await client.getGoals()
    XCTAssertEqual(SessionScopeURLStub.requests.count, 4)
  }

  func testShortCachesStayEmptyWhileNobodyIsSignedIn() async throws {
    await fixture.establish(authOwnerID: nil)
    await client.setTestAuthHeader("Bearer unowned")
    for _ in 1...2 {
      _ = try await client.getConversationsCount()
      _ = try await client.getGoals()
    }
    XCTAssertEqual(SessionScopeURLStub.requests.count, 4)
  }

  func testAnImportStopsWithTheSessionThatStartedIt() async throws {
    let runner = ConnectorImportRunner()
    let client = client
    let fixture = fixture
    let next = ownerB
    let header = bearer(for: ownerB)
    var saved: Result<[Goal], any Error>?
    let run = runner.start(connectorID: "gmail", progressTitle: "", progressDetail: "") { _ in
      await fixture.establish(authOwnerID: next)
      await client.setTestAuthHeader(header)
      do { saved = .success(try await client.getGoals()) } catch { saved = .failure(error) }
      return .failure(message: "")
    }
    await run?.value

    XCTAssertThrowsError(try XCTUnwrap(saved).get()) { XCTAssertTrue($0 is CancellationError) }
    XCTAssertEqual(SessionScopeURLStub.requests.count, 0)
  }

  func testDetachedWorkStopsWithTheSessionThatStartedIt() async throws {
    let client = client
    let fixture = fixture
    let next = ownerB
    let header = bearer(for: ownerB)
    let work = RecordingOwnerScope.detached(ownerID: ownerA) {
      await fixture.establish(authOwnerID: next)
      await client.setTestAuthHeader(header)
      _ = try? await client.getGoals()
    }
    try await XCTUnwrap(work).value

    XCTAssertEqual(SessionScopeURLStub.requests.count, 0)
    XCTAssertNil(RecordingOwnerScope.detached(ownerID: ownerA) {}, "that account is no longer signed in")
  }

  // MARK: - Helpers

  private func bearer(for ownerID: String) -> String {
    let payload = Data(#"{"user_id":"\#(ownerID)"}"#.utf8).base64EncodedString()
    return "Bearer e30.\(payload).signature"
  }

  private func assertUserChanged(
    _ request: () async throws -> Void, file: StaticString = #filePath, line: UInt = #line
  ) async {
    do {
      try await request()
      XCTFail("the request belongs to an account that is no longer signed in", file: file, line: line)
    } catch AuthError.userChangedDuringRequest {
    } catch {
      XCTFail("unexpected error: \(error)", file: file, line: line)
    }
  }
}
