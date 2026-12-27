import Foundation
import GRDB

/// Recordings made while nobody was signed in, after which another account signed in.
///
/// Nobody knows whose words they are. They leave the account's database, and with it its chat,
/// search and uploads, for one file each in the account's own folder. The account answers: keep
/// brings the recording back, delete removes it, and without an answer it stays where it is.
struct SignedOutRecordings: Sendable {
  struct Item: Identifiable, Equatable, Sendable {
    let id: String
    let startedAt: Date
    let duration: TimeInterval
  }

  private struct Contents: Codable {
    var session: [String: Value]
    var rows: [String: [[String: Value]]]
  }

  private static let sessionTable = "transcription_sessions"
  private static let childTables = ["transcription_segments", "live_notes"]
  /// A recording the account wants back, until it is in the database again.
  private static let keptSuffix = ".keep"

  let ownerDirectory: URL

  private var directory: URL { ownerDirectory.appendingPathComponent("signed-out-recordings", isDirectory: true) }

  private func file(_ id: String) -> URL { directory.appendingPathComponent(id).appendingPathExtension("json") }

  private var ids: [String] {
    let files = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
    return files.filter { $0.pathExtension == "json" }.map { $0.deletingPathExtension().lastPathComponent }
  }

  /// Oldest first. The name says when it was recorded and for how long.
  var items: [Item] {
    ids.compactMap { id in
      let parts = id.split(separator: "-")
      guard parts.count == 3, let start = Int64(parts[1]), let seconds = Int64(parts[2]) else { return nil }
      return Item(
        id: id, startedAt: Date(timeIntervalSince1970: TimeInterval(start) / 1000), duration: TimeInterval(seconds))
    }.sorted { $0.startedAt < $1.startedAt }
  }

  // MARK: - Out of the database

  /// Runs on every open of the database, before anything else can read it. Safe to repeat after a
  /// crash: the file has the same name every time, and the rows go only once it is on disk.
  func setAside(from database: DatabasePool, history: SignInHistory = SignInHistory()) throws {
    for id in ids where id.hasSuffix(Self.keptSuffix) {
      _ = try database.write { try restore(file(id), into: $0) }
      try FileManager.default.removeItem(at: file(id))
    }
    let sessions = try database.write { db -> [Int64] in
      // The app ended before it could split the recording that was running when the login ended.
      if let end = history.lastLoginEnd {
        try db.execute(
          sql: """
            UPDATE transcription_sessions SET signedOutStretch = ?
            WHERE signedOutStretch IS NULL AND status = 'recording' AND startedAt <= ?
              AND EXISTS (
                SELECT 1 FROM transcription_segments
                WHERE sessionId = transcription_sessions.id AND createdAt > ?)
            """, arguments: [end.stretch, end.at, end.at])
      }
      return try Int64.fetchAll(
        db, sql: "SELECT id FROM transcription_sessions WHERE signedOutStretch != ? AND backendSynced = 0",
        arguments: [history.stretch])
    }
    for id in sessions {
      try database.write { try setAside(session: id, $0) }
    }
    if !sessions.isEmpty { log("SignedOutRecordings: \(sessions.count) recordings wait for an answer") }
  }

  private func setAside(session id: Int64, _ db: Database) throws {
    guard let record = try TranscriptionSessionRecord.fetchOne(db, key: id),
      let row = try Row.fetchOne(db, sql: "SELECT * FROM transcription_sessions WHERE id = ?", arguments: [id])
    else { return }
    let lastWord = try Double.fetchOne(
      db, sql: "SELECT MAX(endTime) FROM transcription_segments WHERE sessionId = ?", arguments: [id])
    if let lastWord {
      var contents = Contents(session: try Value.columns(of: row), rows: [:])
      // The row gets a new number when it comes back; the server must still see one recording.
      contents.session["clientConversationId"] = .text(
        ConversationFinalizationService.localClientConversationId(session: record, sessionId: id))
      for table in Self.childTables {
        contents.rows[table] = try Row.fetchAll(
          db, sql: "SELECT * FROM \(table) WHERE sessionId = ? ORDER BY id", arguments: [id]
        ).map(Value.columns)
      }
      let start = Int64((record.startedAt.timeIntervalSince1970 * 1000).rounded())
      let seconds = record.finishedAt?.timeIntervalSince(record.startedAt) ?? lastWord
      try write(contents, to: file("\(id)-\(start)-\(Int64(max(seconds, 1).rounded()))"))
    }
    try TranscriptionSessionRecord.deleteOne(db, key: id)
  }

  private func write(_ contents: Contents, to file: URL) throws {
    try FileManager.default.createDirectory(
      at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    try JSONEncoder().encode(contents).write(to: file, options: .atomic)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    let handle = try FileHandle(forUpdating: file)
    defer { try? handle.close() }
    try handle.synchronize()
  }

  // MARK: - The answer

  func delete(_ id: String) throws { try FileManager.default.removeItem(at: file(id)) }

  /// The recording's new row. The answer is on disk first, so a crash cannot ask again.
  func keep(_ id: String, in database: DatabasePool) async throws -> TranscriptionSessionRecord? {
    let kept = file(id + Self.keptSuffix)
    try FileManager.default.moveItem(at: file(id), to: kept)
    do {
      let record = try await database.write { try restore(kept, into: $0) }
      try FileManager.default.removeItem(at: kept)
      return record
    } catch {
      try? FileManager.default.moveItem(at: kept, to: file(id))
      throw error
    }
  }

  private func restore(_ file: URL, into db: Database) throws -> TranscriptionSessionRecord? {
    var contents = try JSONDecoder().decode(Contents.self, from: Data(contentsOf: file))
    let known = try TranscriptionSessionRecord.fetchOne(
      db, sql: "SELECT * FROM transcription_sessions WHERE clientConversationId = ?",
      arguments: [contents.session["clientConversationId"]])
    if let known { return known }
    contents.session["signedOutStretch"] = .null
    if contents.session["status"] != .text(TranscriptionSessionStatus.recording.rawValue) {
      contents.session["status"] = .text(TranscriptionSessionStatus.pendingUpload.rawValue)
      contents.session["retryCount"] = .integer(0)
    }
    try insert(contents.session, into: Self.sessionTable, db)
    let id = db.lastInsertedRowID
    for table in Self.childTables {
      for var row in contents.rows[table] ?? [] {
        row["sessionId"] = .integer(id)
        try insert(row, into: table, db)
      }
    }
    return try TranscriptionSessionRecord.fetchOne(db, key: id)
  }

  /// Leaves out the old row number and columns this version of the app does not have.
  private func insert(_ values: [String: Value], into table: String, _ db: Database) throws {
    let columns = try db.columns(in: table).map(\.name).filter { $0 != "id" && values[$0] != nil }
    try db.execute(
      sql: """
        INSERT INTO \(table) (\(columns.map { "\"\($0)\"" }.joined(separator: ", ")))
        VALUES (\(columns.map { _ in "?" }.joined(separator: ", ")))
        """, arguments: StatementArguments(columns.map { values[$0] }))
  }
}

extension SignedOutRecordings {
  /// A stored column value as it is, so a file does not depend on the record's Swift shape.
  fileprivate enum Value: Codable, Equatable, DatabaseValueConvertible {
    case null
    case integer(Int64)
    case real(Double)
    case text(String)

    static func columns(of row: Row) throws -> [String: Value] {
      try Dictionary(uniqueKeysWithValues: row.map { column, value in (column, try Value(value)) })
    }

    private init(_ value: DatabaseValue) throws {
      switch value.storage {
      case .null: self = .null
      case .int64(let value): self = .integer(value)
      case .double(let value): self = .real(value)
      case .string(let value): self = .text(value)
      case .blob: throw TranscriptionStorageError.invalidState("Unexpected binary column in a recording")
      }
    }

    init(from decoder: Decoder) throws {
      let container = try decoder.singleValueContainer()
      if container.decodeNil() {
        self = .null
      } else if let value = try? container.decode(Int64.self) {
        self = .integer(value)
      } else if let value = try? container.decode(Double.self) {
        self = .real(value)
      } else {
        self = .text(try container.decode(String.self))
      }
    }

    func encode(to encoder: Encoder) throws {
      var container = encoder.singleValueContainer()
      switch self {
      case .null: try container.encodeNil()
      case .integer(let value): try container.encode(value)
      case .real(let value): try container.encode(value)
      case .text(let value): try container.encode(value)
      }
    }

    var databaseValue: DatabaseValue {
      switch self {
      case .null: .null
      case .integer(let value): value.databaseValue
      case .real(let value): value.databaseValue
      case .text(let value): value.databaseValue
      }
    }

    static func fromDatabaseValue(_ dbValue: DatabaseValue) -> Value? { try? Value(dbValue) }
  }
}

extension TranscriptionStorage {
  func signedOutRecordings() async throws -> [SignedOutRecordings.Item] {
    _ = try await ensureInitialized()
    return await RewindDatabase.shared.signedOutRecordings()?.items ?? []
  }

  func deleteSignedOutRecording(_ id: String) async throws {
    _ = try await ensureInitialized()
    try await RewindDatabase.shared.signedOutRecordings()?.delete(id)
  }

  /// Put the recording back; from here on it is saved like any other. Returns its row.
  func keepSignedOutRecording(_ id: String) async throws -> Int64 {
    let database = try await ensureInitialized()
    guard let record = try await RewindDatabase.shared.signedOutRecordings()?.keep(id, in: database),
      let sessionId = record.id
    else { throw TranscriptionStorageError.sessionNotFound }
    // It was still running when the app ended.
    if record.status == .recording { try await finishSession(id: sessionId, reason: .crashRecovery) }
    return sessionId
  }
}
