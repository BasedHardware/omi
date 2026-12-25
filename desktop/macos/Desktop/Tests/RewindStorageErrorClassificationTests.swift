import AVFoundation
import XCTest

@testable import Omi_Computer

/// Regression coverage for #9193: Rewind storage failures must reach the logger
/// with their structured error.
final class RewindStorageErrorClassificationTests: XCTestCase {
  func testStorageWriterFailuresPassStructuredErrorsToLogger() throws {
    let testFile = URL(fileURLWithPath: #filePath)
    let desktopDir = testFile.deletingLastPathComponent().deletingLastPathComponent()
    // omi-test-quality: source-inspection -- static contract: structured Rewind storage-writer errors must reach logError
    let encoder = try String(
      contentsOf: desktopDir.appendingPathComponent("Sources/Rewind/Core/VideoChunkEncoder.swift"),
      encoding: .utf8
    )
    // omi-test-quality: source-inspection -- static contract: structured Rewind storage-writer errors must reach logError
    let indexer = try String(
      contentsOf: desktopDir.appendingPathComponent("Sources/Rewind/Services/RewindIndexer.swift"),
      encoding: .utf8
    )
    // omi-test-quality: source-inspection -- static contract: all fire-and-forget Rewind writer flushes preserve errors for classification
    let resourceMonitor = try String(
      contentsOf: desktopDir.appendingPathComponent("Sources/ResourceMonitor.swift"),
      encoding: .utf8
    )
    // omi-test-quality: source-inspection -- static contract: all fire-and-forget Rewind writer flushes preserve errors for classification
    let proactiveAssistantsPlugin = try String(
      contentsOf: desktopDir.appendingPathComponent("Sources/ProactiveAssistants/ProactiveAssistantsPlugin.swift"),
      encoding: .utf8
    )

    XCTAssertTrue(
      encoder.contains(
        #"VideoChunkEncoder: Failed to start video writer (\(consecutiveWriteFailures)/\(maxConsecutiveFailures))"#
      ))
    XCTAssertTrue(
      encoder.contains(
        #"VideoChunkEncoder: Failed to write frame (\(consecutiveWriteFailures)/\(maxConsecutiveFailures))"#
      ))
    XCTAssertTrue(indexer.contains(#"logError("RewindIndexer: Failed to process frame", error: error)"#))
    // CGImage frame path carries structured StorageFailureDiagnostics context (multi-line call).
    XCTAssertTrue(indexer.contains(#""RewindIndexer: Failed to process CGImage frame""#))
    XCTAssertTrue(indexer.contains(#"error: error,"#))
    // The metadata-carrying processFrame overload was the focus_sessions writer and is deleted (SCA-335).
    // DeadProactivePathTests now guards the inverse: that RewindIndexer never regains a focusStatus writer.
    XCTAssertTrue(indexer.contains(#"logError("RewindIndexer: Failed to flush video chunk", error: error)"#))
    XCTAssertTrue(
      encoder.contains(#"logError("VideoChunkEncoder: Failed to finalize stale video chunk", error: error)"#))
    XCTAssertFalse(encoder.contains("try? await finalizeCurrentChunk()"))
    XCTAssertTrue(
      resourceMonitor.contains(
        #"logError("ResourceMonitor: Failed to flush video chunk during memory remediation", error: error)"#))
    XCTAssertFalse(resourceMonitor.contains("try? await VideoChunkEncoder.shared.flushCurrentChunk()"))
    XCTAssertTrue(
      proactiveAssistantsPlugin.contains(
        #"logError("ProactiveAssistantsPlugin: Failed to flush video chunk before power cadence switch", error: error)"#
      ))
  }
}
