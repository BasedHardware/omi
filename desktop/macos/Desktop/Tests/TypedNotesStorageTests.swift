import XCTest

@testable import Omi_Computer

/// Notes typed during a recording used to vanish when it stopped: the rows stayed in
/// the database, but no page read them again.
final class TypedNotesStorageTests: XCTestCase {
  func testTypedNotesAreFoundByTheFinishedConversation() async throws {
    let fixture = try await RewindStorageTestIsolation.setUp(userIdPrefix: "typed-notes")
    let recorded = try await TranscriptionStorage.shared.startSession(source: "desktop")
    let other = try await TranscriptionStorage.shared.startSession(source: "desktop")
    try await TranscriptionStorage.shared.bindBackendConversation(id: recorded, backendId: "conversation-1")
    try await TranscriptionStorage.shared.bindBackendConversation(id: other, backendId: "conversation-2")
    let start = Date(timeIntervalSince1970: 1_700_000_000)
    let notes = NoteStorage.shared
    try await notes.createNote(
      sessionId: recorded, text: "second", timestamp: start.addingTimeInterval(60), isAiGenerated: false)
    try await notes.createNote(sessionId: recorded, text: "first", timestamp: start, isAiGenerated: false)
    try await notes.createNote(sessionId: recorded, text: "generated", isAiGenerated: true)
    try await notes.createNote(sessionId: other, text: "elsewhere", isAiGenerated: false)

    let found = try await notes.getTypedNotes(conversationID: "conversation-1")
    XCTAssertEqual(found.map(\.text), ["first", "second"])
    await RewindStorageTestIsolation.tearDown(userDir: fixture.userDir)
  }
}
