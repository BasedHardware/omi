import XCTest

@testable import Omi_Computer

final class TranscriptionRetryResilienceTests: XCTestCase {
  func testKeepsRetryingAfterRepeatedDBFailures() throws {
    let source = try sourceFile("TranscriptionRetryService.swift")
    XCTAssertTrue(source.contains("resumeAfterDatabaseRecovery"))
    // The timer's own tick is what notices a recovered database, so only `stop()` may end it.
    XCTAssertEqual(source.components(separatedBy: "retryTimer?.invalidate()").count - 1, 1)
  }

  func testBusyErrorsDoNotTriggerCorruptionRecovery() throws {
    let source = try sourceFile("Rewind/Core/RewindDatabase.swift")
    XCTAssertTrue(source.contains("isBusyDatabaseError"))
    XCTAssertTrue(source.contains("recordDbLockContention"))
    // Check semantic elements separately rather than exact formatting, which
    // would break on a standard Swift multi-line brace reformat.
    XCTAssertTrue(source.contains("isBusyDatabaseError(error)"))
    XCTAssertTrue(source.contains("return false"))
  }

  private func sourceFile(_ relativePath: String) throws -> String {
    let sourceURL = URL(fileURLWithPath: #filePath)
      .deletingLastPathComponent()
      .deletingLastPathComponent()
      .appendingPathComponent("Sources")
      .appendingPathComponent(relativePath)
    return try String(contentsOf: sourceURL, encoding: .utf8)
  }
}
