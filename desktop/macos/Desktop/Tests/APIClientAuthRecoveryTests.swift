import XCTest

@testable import Omi_Computer

final class APIClientAuthRecoveryTests: XCTestCase {
  func testAPIClientCentralizes401RefreshAndInvalidate() throws {
    let source = try [
      sourceFile("APIClient.swift"),
      sourceFile("APIClient+AuthPolicy.swift"),
    ].joined(separator: "\n")
    XCTAssertTrue(source.contains("invalidateSessionAfterUnauthorized"))
    XCTAssertTrue(source.contains("authorizedRetryRequest"))
    XCTAssertTrue(source.contains("struct RequestAuthPolicy"))
    XCTAssertTrue(source.contains("sessionPreserving"))
    XCTAssertTrue(source.contains("AuthSessionCoordinator.shared.handleHTTPUnauthorized"))
    XCTAssertTrue(source.contains("performVoidRequest"))
  }

  func testDeleteUsesShared401RecoveryPath() throws {
    let source = try sourceFile("APIClient.swift")
    let deleteRange = try XCTUnwrap(source.range(of: "func delete("))
    let requestExecutionRange = try XCTUnwrap(
      source.range(
        of: "// MARK: - Request Execution",
        range: deleteRange.upperBound..<source.endIndex))
    let snippet = String(source[deleteRange.lowerBound..<requestExecutionRange.lowerBound])
    XCTAssertTrue(snippet.contains("performVoidRequest"))
    XCTAssertFalse(snippet.contains("throw APIError.unauthorized"))
  }

  private func sourceRoot() -> URL {
    URL(fileURLWithPath: #filePath)
      .deletingLastPathComponent()
      .deletingLastPathComponent()
      .appendingPathComponent("Sources")
  }

  private func sourceFile(_ relativePath: String) throws -> String {
    try String(contentsOf: sourceRoot().appendingPathComponent(relativePath), encoding: .utf8)
  }
}
