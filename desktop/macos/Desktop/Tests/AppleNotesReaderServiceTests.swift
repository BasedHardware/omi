import GRDB
import XCTest

@testable import Omi_Computer

final class AppleNotesReaderServiceTests: XCTestCase {
  func testPassiveStatusDoesNotReadTheNotesStore() async {
    let status = await AppleNotesReaderService.shared.connectionStatus()
    guard case .needsAccess(_, let reasonCode) = status else {
      return XCTFail("Expected passive status to avoid reading Notes, got \(status)")
    }
    XCTAssertEqual(reasonCode, "user_initiated_read_required")
  }
  func testClassifiesSqliteAuthorizationDeniedAsPermissionError() {
    let error = NSError(
      domain: "GRDB",
      code: 23,
      userInfo: [NSLocalizedDescriptionKey: "SQLite error 23: authorization denied"]
    )

    guard
      case .authorizationDenied(let path) = AppleNotesReaderService.classifyReadError(
        error, path: "/notes/NoteStore.sqlite")
    else {
      return XCTFail("Expected authorizationDenied classification")
    }
    XCTAssertEqual(path, "/notes/NoteStore.sqlite")
  }

  func testResolveSelectedFolderAcceptsAndInfersNotesContainer() throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let home = root.appendingPathComponent("home", isDirectory: true)
    let groupContainers = home.appendingPathComponent("Library/Group Containers", isDirectory: true)
    let notesContainer = groupContainers.appendingPathComponent("group.com.apple.notes", isDirectory: true)
    try FileManager.default.createDirectory(at: notesContainer, withIntermediateDirectories: true)

    XCTAssertEqual(
      try AppleNotesReaderService.resolveSelectedFolder(groupContainers, homeDirectory: home).path,
      notesContainer.path
    )
    XCTAssertEqual(
      try AppleNotesReaderService.resolveSelectedFolder(notesContainer, homeDirectory: home).path,
      notesContainer.path
    )
  }

  func testReadRecentNotesResolvesLegacyGroupContainersSelection() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let groupContainers = root.appendingPathComponent("Library/Group Containers", isDirectory: true)
    let notesContainer = try makeNotesContainerFixture(in: groupContainers, withSchema: true)
    let store = notesContainer.appendingPathComponent("NoteStore.sqlite")
    let dbQueue = try DatabaseQueue(path: store.path)
    try await dbQueue.write { db in
      try db.execute(
        sql: """
            INSERT INTO ZICCLOUDSYNCINGOBJECT
              (Z_PK, ZTITLE1, ZSNIPPET, ZMODIFICATIONDATE1, ZMARKEDFORDELETION)
            VALUES (?, ?, ?, ?, ?)
          """,
        arguments: [1, "Legacy folder import", "Parent folder still works", 42.0, 0]
      )
    }

    let notes = try await AppleNotesReaderService.shared.readRecentNotes(
      maxResults: 10,
      selectedFolderPath: groupContainers.path,
      userInitiated: true
    )

    XCTAssertEqual(notes.count, 1)
    XCTAssertEqual(notes.first?.title, "Legacy folder import")
  }

  func testResolveSelectedFolderRejectsUnrelatedFolder() throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let unrelated = root.appendingPathComponent("Documents", isDirectory: true)
    try FileManager.default.createDirectory(at: unrelated, withIntermediateDirectories: true)

    XCTAssertThrowsError(try AppleNotesReaderService.resolveSelectedFolder(unrelated, homeDirectory: root)) { error in
      guard case .invalidSelectedFolder(let path) = error as? AppleNotesReaderError else {
        return XCTFail("Expected invalidSelectedFolder, got \(error)")
      }
      XCTAssertEqual(path, unrelated.path)
    }
  }

  func testReadProbeRejectsInvalidFolderBeforeEnteringReaderActor() throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let invalidPath = root.appendingPathComponent("not-apple-notes", isDirectory: true).path

    XCTAssertThrowsError(
      try AppleNotesReadProbe.resolveRequestedFolder(
        path: invalidPath,
        homeDirectory: root
      )
    ) { error in
      guard case .invalidSelectedFolder(let path) = error as? AppleNotesReaderError else {
        return XCTFail("Expected invalidSelectedFolder, got \(error)")
      }
      XCTAssertEqual(path, invalidPath)
    }
  }

  func testReadRecentNotesFromSelectedFolderFixture() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let notesContainer = try makeNotesContainerFixture(in: root, withSchema: true)
    let store = notesContainer.appendingPathComponent("NoteStore.sqlite")
    let dbQueue = try DatabaseQueue(path: store.path)
    try await dbQueue.write { db in
      try db.execute(
        sql: """
            INSERT INTO ZICCLOUDSYNCINGOBJECT
              (Z_PK, ZTITLE1, ZSNIPPET, ZMODIFICATIONDATE1, ZMARKEDFORDELETION)
            VALUES (?, ?, ?, ?, ?)
          """,
        arguments: [1, "Launch checklist", "Ship Notes connector", 42.0, 0]
      )
    }

    let notes = try await AppleNotesReaderService.shared.readRecentNotes(
      maxResults: 10,
      selectedFolderPath: notesContainer.path,
      userInitiated: true
    )

    XCTAssertEqual(notes.count, 1)
    XCTAssertEqual(notes.first?.title, "Launch checklist")
    XCTAssertEqual(notes.first?.summary, "Ship Notes connector")
  }

  func testReadsNotesRatherThanTheAttachmentsInsideThem() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }
    let notesContainer = try makeNotesContainerFixture(in: root, withSchema: true)
    let dbQueue = try DatabaseQueue(path: notesContainer.appendingPathComponent("NoteStore.sqlite").path)
    try await dbQueue.write { db in
      try db.execute(
        sql: """
          INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZIDENTIFIER, ZTITLE2) VALUES
            (1, 'DefaultFolder-CloudKit', 'Notes'), (2, 'TrashFolder-CloudKit', 'Recently Deleted');
          INSERT INTO ZICCLOUDSYNCINGOBJECT
            (Z_PK, ZTITLE1, ZSNIPPET, ZMODIFICATIONDATE1, ZFOLDER, ZMARKEDFORDELETION, ZISPASSWORDPROTECTED) VALUES
            (10, 'Trip plan', 'Fly on Friday', 50, 1, 0, 0),
            (11, 'Q3 invoice.pdf', 'Paid', 40, 1, 0, NULL),
            (12, 'Thrown away', 'Old', 60, 2, 0, 0),
            (13, 'Locked', NULL, 70, 1, 0, 1),
            (14, 'Deleted', 'Gone', 80, 1, 1, 0);
          INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZTITLE, ZSUMMARY, ZMODIFICATIONDATE, ZNOTE, ZMARKEDFORDELETION)
            VALUES (20, 'boarding-pass.png', 'Document Documents Papers', 90, 10, 0);
          """)
    }

    let notes = try await AppleNotesReaderService.shared.readRecentNotes(
      maxResults: 10, selectedFolderPath: notesContainer.path, userInitiated: true)

    XCTAssertEqual(notes.map(\.title), ["Trip plan", "Q3 invoice.pdf"])
    XCTAssertEqual(notes.first?.summary, "Fly on Friday")
  }

  func testReadRecentNotesClampsNegativeLimit() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let notesContainer = try makeNotesContainerFixture(in: root, withSchema: true)

    let notes = try await AppleNotesReaderService.shared.readRecentNotes(
      maxResults: -1,
      selectedFolderPath: notesContainer.path,
      userInitiated: true
    )

    XCTAssertTrue(notes.isEmpty)
  }

  func testConnectionStatusTreatsZeroNotesAsReadable() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let notesContainer = try makeNotesContainerFixture(in: root, withSchema: true)
    let status = await AppleNotesReaderService.shared.connectionStatus(
      maxResults: 10,
      selectedFolderPath: notesContainer.path,
      userInitiated: true
    )

    guard case .connected(let noteCount, _) = status else {
      return XCTFail("Expected connected status, got \(status)")
    }
    XCTAssertEqual(noteCount, 0)
    XCTAssertTrue(status.isConnected)
  }

  func testValidateSelectedFolderClassifiesSchemaFailure() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let notesContainer = try makeNotesContainerFixture(in: root, withSchema: false)
    _ = try DatabaseQueue(path: notesContainer.appendingPathComponent("NoteStore.sqlite").path)

    do {
      _ = try await AppleNotesReaderService.shared.validateSelectedFolder(path: notesContainer.path, remember: false)
      XCTFail("Expected schema validation to fail")
    } catch let error as AppleNotesReaderError {
      XCTAssertEqual(error.reasonCode, "schema_unavailable")
    }
  }

  func testReadOutcomeClassifiesPathFailuresAsNeedsAccess() {
    let outcome = AppleNotesReaderService.classifyReadOutcome(
      noteCount: nil,
      error: .invalidSelectedFolder(path: "/tmp/wrong")
    )

    XCTAssertEqual(
      outcome,
      .needsAccess(
        message: "Choose the Apple Notes folder named group.com.apple.notes.",
        reasonCode: "invalid_selected_folder"
      )
    )
  }

  func testReadOutcomeClassifiesSchemaAndReadFailuresAsErrors() {
    XCTAssertEqual(
      AppleNotesReaderService.classifyReadOutcome(
        noteCount: nil,
        error: .schemaUnavailable(path: "/notes/NoteStore.sqlite")
      ),
      .error(
        message: "Apple Notes data store could not be read because its database format was not recognized.",
        reasonCode: "schema_unavailable"
      )
    )

    XCTAssertEqual(
      AppleNotesReaderService.classifyReadOutcome(
        noteCount: nil,
        error: .storeReadFailed(path: "/notes/NoteStore.sqlite", reason: "disk I/O error")
      ),
      .error(
        message: "Apple Notes data store could not be read: disk I/O error",
        reasonCode: "store_read_failed"
      )
    )
  }

  func testConnectionStatusSurfacesSchemaFailureAsError() async throws {
    let root = try makeTemporaryDirectory()
    defer { try? FileManager.default.removeItem(at: root) }

    let notesContainer = try makeNotesContainerFixture(in: root, withSchema: false)
    _ = try DatabaseQueue(path: notesContainer.appendingPathComponent("NoteStore.sqlite").path)
    let status = await AppleNotesReaderService.shared.connectionStatus(
      maxResults: 10,
      selectedFolderPath: notesContainer.path,
      userInitiated: true
    )

    guard case .error(let message, let reasonCode) = status else {
      return XCTFail("Expected error status, got \(status)")
    }
    XCTAssertEqual(reasonCode, "schema_unavailable")
    XCTAssertTrue(message.contains("database format was not recognized"))
  }

  private func makeNotesContainerFixture(in root: URL, withSchema: Bool) throws -> URL {
    let notesContainer = root.appendingPathComponent("group.com.apple.notes", isDirectory: true)
    try FileManager.default.createDirectory(at: notesContainer, withIntermediateDirectories: true)
    let store = notesContainer.appendingPathComponent("NoteStore.sqlite")
    let dbQueue = try DatabaseQueue(path: store.path)
    if withSchema {
      try dbQueue.write { db in
        try db.execute(
          sql: """
              CREATE TABLE ZICCLOUDSYNCINGOBJECT (
                Z_PK INTEGER PRIMARY KEY,
                ZIDENTIFIER TEXT,
                ZTITLE TEXT,
                ZTITLE1 TEXT,
                ZTITLE2 TEXT,
                ZSUMMARY TEXT,
                ZSNIPPET TEXT,
                ZMODIFICATIONDATE REAL,
                ZMODIFICATIONDATE1 REAL,
                ZNOTE INTEGER,
                ZFOLDER INTEGER,
                ZISPASSWORDPROTECTED INTEGER,
                ZMARKEDFORDELETION INTEGER
              )
            """
        )
      }
    }
    return notesContainer
  }

  private func makeTemporaryDirectory() throws -> URL {
    let url = FileManager.default.temporaryDirectory
      .appendingPathComponent("AppleNotesReaderServiceTests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    return url
  }
}
