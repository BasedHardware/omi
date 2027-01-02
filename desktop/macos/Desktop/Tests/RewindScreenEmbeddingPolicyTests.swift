import Foundation
import XCTest
import os

@testable import Omi_Computer

private final class ScreenRouteSpy: Sendable {
  private let state = OSAllocatedUnfairLock(initialState: [ScreenEmbeddingPolicy]())
  func record(_ policy: ScreenEmbeddingPolicy) { state.withLock { $0.append(policy) } }
  func snapshot() -> [ScreenEmbeddingPolicy] { state.withLock { $0 } }
}

@MainActor
final class RewindScreenEmbeddingPolicyTests: XCTestCase {
  private var userDir: URL?

  override func setUp() async throws {
    userDir = try await RewindStorageTestIsolation.setUp(userIdPrefix: "screen-policy").userDir
  }

  override func tearDown() async throws {
    await RewindStorageTestIsolation.tearDown(userDir: userDir)
  }

  func testFreeCaptureWritesLocalVector() async throws {
    try await assertCapture(
      plan: .basic, status: .active, available: true, hardKill: false, localRows: 1)
  }

  func testUnknownCaptureWritesLocalVector() async throws {
    try await assertCapture(plan: nil, status: nil, available: true, hardKill: false, localRows: 1)
  }

  func testFreeCaptureWithoutEngineStaysFTSOnly() async throws {
    try await assertCapture(
      plan: .basic, status: .active, available: false, hardKill: false, localRows: 0)
  }

  func testPaidCaptureWritesLocalVector() async throws {
    try await assertCapture(
      plan: .operator, status: .active, available: true, hardKill: false, localRows: 1)
  }

  func testPaidCaptureWithoutEngineStaysFTSOnly() async throws {
    try await assertCapture(
      plan: .operator, status: .active, available: false, hardKill: false, localRows: 0)
  }

  func testHardKillLeavesUnknownPlanFTSOnly() async throws {
    try await assertCapture(plan: nil, status: nil, available: true, hardKill: true, localRows: 0)
  }

  private func assertCapture(
    plan: SubscriptionPlanType?, status: SubscriptionStatusType?, available: Bool, hardKill: Bool, localRows: Int
  ) async throws {
    let engine = HashEmbeddingEngine()
    let flags = LocalEmbeddingKillSwitches(isDisabled: hardKill, forcedEngineRaw: nil)
    let decision = ScreenEmbeddingPolicy(
      plan: plan, status: status, localRoute: available ? .engine(engine) : .none, killSwitches: flags)
    var runtime = LocalEmbeddingRuntime(
      engines: available ? [engine] : [], killSwitches: flags,
      defaultEngineID: engine.engineID, record: { _, _ in })
    runtime.probe = { _ in
      LocalEmbeddingProbe(
        appleSilicon: true, assetsAvailable: true, fixtureSucceeded: true, elapsed: .zero, dimension: 8)
    }
    let routes = ScreenRouteSpy()
    let owner = try XCTUnwrap(RewindCaptureOwnerSnapshot.capture())
    let timestamp = Date(timeIntervalSince1970: 1_200)
    let text = "synthetic screen policy fixture with enough OCR text"
    let screenshot = try await RewindDatabase.shared.insertScreenshot(
      Screenshot(
        timestamp: timestamp, appName: "SyntheticApp", windowTitle: nil, imagePath: "",
        ocrText: text, isIndexed: true))
    let id = try XCTUnwrap(screenshot.id)

    await RewindIndexer.indexScreenshotEmbeddings(
      id: id, ocrText: text, appName: "SyntheticApp", windowTitle: nil,
      ownerSnapshot: owner, runtime: runtime, policy: { _, _ in decision },
      record: { routes.record($0) })
    XCTAssertEqual(routes.snapshot(), [decision], "one decision counter per frame")
    let store = try await RewindDatabase.shared.localEmbeddingStore(owner: owner)
    let rows = try store.readBatch(
      modelID: engine.modelID, dimension: engine.dimension, startDate: nil, endDate: nil, appFilter: nil)
    XCTAssertEqual(rows.count, localRows)
    let keywords = try store.keywordCandidates(
      query: "synthetic", startDate: nil, endDate: nil, appFilter: nil, sourceKinds: [.screenshot])
    XCTAssertEqual(keywords.map(\.sourceId), [id], "OCR and FTS survive every vector route")
    let database = await RewindDatabase.shared.getDatabaseQueue()
    let storedCloudVectors = try await XCTUnwrap(database).read { db in
      try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM screenshots WHERE embedding IS NOT NULL")
    }
    XCTAssertEqual(storedCloudVectors, 0, "no plan gets a cloud vector of its screen text")
  }
}
