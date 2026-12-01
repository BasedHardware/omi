import Foundation
import XCTest

@testable import Omi_Computer

#if DEBUG
  extension DesktopDiagnosticsManagerTests {
    func testTelemetryFlagsStayOffAndDoNotRetireHealthEvents() throws {
      XCTAssertFalse(ClientTelemetryFlags.postHogRetirementEnabled)
      XCTAssertFalse(ClientTelemetryFlags.retiresInfrastructurePostHog)
      ClientTelemetryFlags.setPostHogRetirementForTests(true)
      XCTAssertTrue(ClientTelemetryFlags.postHogRetirementEnabled)
      XCTAssertFalse(ClientTelemetryFlags.retiresInfrastructurePostHog)

      DesktopDiagnosticsManager.shared.recordVoiceTurnTerminal(
        turnID: UUID().uuidString,
        reason: "success",
        route: "hub",
        intent: "hold",
        durationMs: 1_000,
        answerDelivered: true,
        staleEventCount: 0,
        invalidTransitionCount: 0)
      let snapshot = try telemetrySnapshot()
      XCTAssertEqual(snapshot["event"] as? String, "voice_turn_terminal")
    }

    func testFallbackKeepsItsBucketedHealthEvent() throws {
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "brand_new_area",
        from: "Cloud Tasks!",
        to: "",
        reason: "totally_novel_failure",
        outcome: .degraded)
      DesktopDiagnosticsManager.shared.recordFallback(
        area: "realtime_hub",
        from: "openai",
        to: "gemini",
        reason: "auth",
        outcome: .recovered)

      let snapshot = try telemetrySnapshot()
      XCTAssertEqual(snapshot["event"] as? String, "fallback_triggered")
      XCTAssertEqual(snapshot["area"] as? String, "realtime_hub")
      XCTAssertEqual(snapshot["reason"] as? String, "auth")
    }

    private func telemetrySnapshot() throws -> [String: Any] {
      let url = try XCTUnwrap(DesktopDiagnosticsManager.shared.writeDiagnosticsAttachment())
      defer { try? FileManager.default.removeItem(at: url) }
      let data = try Data(contentsOf: url)
      let root = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
      let snapshots = try XCTUnwrap(root["snapshots"] as? [[String: Any]])
      return try XCTUnwrap(snapshots.last)
    }
  }
#endif
