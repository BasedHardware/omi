import XCTest

@testable import Omi_Computer

/// Secrets that must not reach the unified log, and per-Mac grants that must not
/// outlive the account that granted them.
final class AuthSecretHygieneTests: XCTestCase {
  private var tempRoot = FileManager.default.temporaryDirectory

  override func setUpWithError() throws {
    try super.setUpWithError()
    DesktopKeychainStore.resetTestHooks()
    tempRoot = FileManager.default.temporaryDirectory
      .appendingPathComponent("auth-hygiene-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: tempRoot, withIntermediateDirectories: true)
    DesktopKeychainStore.backendOverride = .developerFile
    DesktopKeychainStore.developerSecretStoreOverride = DesktopDeveloperSecretStore(
      rootDirectory: tempRoot, bundleIdentifier: "com.omi.omi-auth-hygiene-tests")
  }

  override func tearDownWithError() throws {
    DesktopKeychainStore.resetTestHooks()
    try? FileManager.default.removeItem(at: tempRoot)
    try super.tearDownWithError()
  }

  func testCallbackURLLogDropsTheQuery() throws {
    let url = try XCTUnwrap(URL(string: "omi-computer-dev://auth/callback?code=abc123&state=s7"))
    let logged = AuthService.safeURLLog(url)
    XCTAssertEqual(logged, "omi-computer-dev://auth/callback")
    XCTAssertFalse(logged.contains("abc123"))
    XCTAssertFalse(logged.contains("s7"))
  }

  func testFirebaseParseFailureNamesMissingFieldsNotTheToken() throws {
    let body = try JSONSerialization.data(withJSONObject: ["idToken": "eyJ.secret.token"])
    XCTAssertThrowsError(try AuthService.decodeFirebaseTokenResult(from: body))

    let summary = AuthService.firebaseParseFailureSummary(body)
    XCTAssertEqual(summary, "missing=refreshToken,localId")
    XCTAssertFalse(summary.contains("eyJ.secret.token"))
    XCTAssertEqual(AuthService.firebaseParseFailureSummary(Data("not json".utf8)), "not_json bytes=8")
  }

  func testAuthErrorLogKeepsOnlyTheProviderCode() throws {
    let cases: [(Any, String)] = [
      (["error": ["code": 400, "message": "TOKEN_EXPIRED"]], "TOKEN_EXPIRED"),
      (["error": ["message": "INVALID_IDP_RESPONSE : id_token eyJ.secret.token for a@b.co"]], "INVALID_IDP_RESPONSE"),
      (["error": "invalid_grant", "error_description": "eyJ.secret.token"], "invalid_grant"),
      (["error": ["message": "eyJhbGciOiJSUzI1NiJ9"]], "unrecognized"),
      (["error": "a@b.co"], "unrecognized"),
      (["error": ["message": "alice rejected"]], "unrecognized"),
      (["detail": "code 4/0secret", "idToken": "eyJ.secret.token"], "unrecognized"),
    ]
    for (body, expected) in cases {
      XCTAssertEqual(AuthService.authErrorCodeForLog(try JSONSerialization.data(withJSONObject: body)), expected)
    }
    XCTAssertEqual(AuthService.authErrorCodeForLog(Data("eyJ.secret.token".utf8)), "not_json")
  }

  func testAuthLogFallsBackToHTTPStatusForUnrecognizedWords() throws {
    for message in ["alice rejected", "ALICE", "NOT_A_PROVIDER_CODE"] {
      let body = try JSONSerialization.data(withJSONObject: ["error": ["message": message]])
      XCTAssertEqual(AuthService.authFailureForLog(status: 400, data: body), "HTTP 400")
    }
    let body = try JSONSerialization.data(withJSONObject: ["error": ["message": "USER_DISABLED : Alice"]])
    XCTAssertEqual(AuthService.authFailureForLog(status: 400, data: body), "HTTP 400: USER_DISABLED")
  }

  func testSignOutClearsTheMachineWideNotionGrant() throws {
    let stored = NotionMCPConnector.StoredAuth(
      accessToken: "notion-access", refreshToken: "notion-refresh",
      expiresAt: Date().addingTimeInterval(3600), clientID: "client")
    let raw = String(decoding: try JSONEncoder().encode(stored), as: UTF8.self)
    XCTAssertTrue(
      DesktopKeychainStore.setString(raw, service: "com.omi.desktop.notion-mcp", account: "oauth"))
    XCTAssertTrue(NotionMCPConnector.shared.isConnected)

    AuthService.clearMachineWideConnectorGrants()

    XCTAssertFalse(NotionMCPConnector.shared.isConnected)
    XCTAssertEqual(
      DesktopKeychainStore.readString(service: "com.omi.desktop.notion-mcp", account: "oauth"), .missing)
  }
}
