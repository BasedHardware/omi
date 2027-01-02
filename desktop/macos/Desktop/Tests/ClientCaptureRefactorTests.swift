import Foundation
import XCTest

@testable import Omi_Computer

final class ClientCaptureRefactorStorageTests: XCTestCase {
  private var owner = ""
  override func setUp() async throws {
    owner = "l5-tests-\(UUID().uuidString)"
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = owner
    await RewindDatabase.shared.configure(userId: owner)
    try await RewindDatabase.shared.initialize()
  }
  override func tearDown() async throws {
    await RewindDatabase.shared.close()
    await TranscriptionStorage.shared.invalidateCache()
    RewindDatabase.currentUserId = nil
    guard !owner.isEmpty else { return }
    let root = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("Omi").appendingPathComponent(owner)
    try? FileManager.default.removeItem(at: root)
  }
  func testStoredRefreshPreservesTheLegacyPositionFallback() async throws {
    let storage = TranscriptionStorage.shared
    let session = try await storage.startSession(source: "desktop")
    func segment(_ key: String, person: String?) -> TranscriptSegment {
      TranscriptSegment(
        id: key, backendId: key, text: "synthetic", speaker: "SPEAKER_01",
        isUser: false, personId: person, start: 0, end: 1)
    }
    func conversation(_ segment: TranscriptSegment) -> ServerConversation {
      ServerConversation(
        id: "conversation", createdAt: Date(), startedAt: Date(), finishedAt: Date(),
        structured: Structured(title: "", overview: "", emoji: "", category: "other", actionItems: [], events: []),
        transcriptSegments: [segment], transcriptSegmentsIncluded: true, geolocation: nil, photos: [], appsResults: [],
        source: .desktop, language: "en", status: .completed, discarded: false, deleted: false, isLocked: false,
        starred: false, folderId: nil, inputDeviceName: nil, deferred: false)
    }
    try await storage.upsertSegmentsFromServerConversation(
      conversation(segment("old", person: nil)), sessionId: session)
    try await storage.updateLiveSpeakerAssignment(sessionId: session, speakerId: 1, personId: "manual-person")
    var rows = try await storage.getSegments(sessionId: session)
    XCTAssertEqual(rows.first?.personId, "manual-person")
    XCTAssertEqual(rows.first?.speakerLabelSource, "manual")

    // Only a recording the server has is refreshed from it.
    _ = try await storage.markSessionCompleted(id: session, backendId: "conversation")
    try await storage.upsertSegmentsFromServerConversation(
      conversation(segment("new", person: "resolved")), sessionId: session)
    rows = try await storage.getSegments(sessionId: session)
    XCTAssertEqual(rows.first?.segmentId, "new")
    XCTAssertEqual(rows.first?.personId, "manual-person")
    XCTAssertEqual(rows.first?.speakerLabelSource, "manual")
  }
}
