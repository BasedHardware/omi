import Foundation
import GRDB
import OmiSupport

/// Recordings made while nobody was signed in, after which another account signed in.
///
/// Nobody knows whose words they are. They leave the account's database, and with it its chat,
/// search and uploads, for one file each in the account's own folder. The account answers: keep
/// brings the recording back, delete removes it, and without an answer it stays where it is.
struct SignedOutRecordings: Sendable {
  struct Item: Identifiable, Equatable, Sendable {
    let id: String
    /// The account that is asked. Its answer counts for no other one.
    let owner: String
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

  let owner: String
  let ownerDirectory: URL

  private var directory: URL { ownerDirectory.appendingPathComponent("signed-out-recordings", isDirectory: true) }

  private func file(_ id: String) throws -> URL {
    guard !id.isEmpty, id.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == ".") }),
      !id.hasPrefix(".")
    else { throw CocoaError(.fileReadInvalidFileName) }
    return directory.appendingPathComponent(id).appendingPathExtension("json")
  }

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
        id: id, owner: owner, startedAt: Date(timeIntervalSince1970: TimeInterval(start) / 1000),
        duration: TimeInterval(seconds))
    }.sorted { $0.startedAt < $1.startedAt }
  }

  // MARK: - Out of the database

  /// How long after the end of a login its recording may still be cut. What was said until then
  /// counts as said before.
  private static let cutTime: TimeInterval = 5
  /// The mark of a recording the account has kept.
  private static let answered = "kept"

  /// The rows that wait for an answer: made in a stretch another account ended, or still going on
  /// after such a stretch began, in whatever state the app left them.
  static func waiting(_ history: SignInHistory = SignInHistory()) -> (sql: String, arguments: StatementArguments) {
    let state = history.state
    return rows(settled: state.settled + [state.open?.id].compactMap { $0 }, foreign: state.foreign)
  }

  /// The rows no upload may take: those, and those of a stretch nobody has ended yet.
  static func barred(_ history: SignInHistory = SignInHistory()) -> (sql: String, arguments: StatementArguments) {
    let state = history.state
    return rows(settled: state.settled, foreign: state.foreign + [state.open].compactMap { $0 })
  }

  private static func rows(
    settled: [String], foreign: [SignInHistory.Stretch]
  ) -> (sql: String, arguments: StatementArguments) {
    let marks = databaseQuestionMarks(count: settled.count + 1)
    var sql = "(signedOutStretch IS NOT NULL AND signedOutStretch NOT IN (\(marks)))"
    var arguments = StatementArguments(settled + [answered])
    for stretch in foreign {
      sql += """
         OR (signedOutStretch IS NOT ? AND startedAt < ?
           AND (finishedAt IS NULL OR finishedAt > ? OR finalizationReason IS ?)
           AND EXISTS (
             SELECT 1 FROM transcription_segments
             WHERE sessionId = transcription_sessions.id AND createdAt > ?))
        """
      arguments += [
        answered, stretch.to ?? .distantFuture, stretch.from.addingTimeInterval(cutTime),
        TranscriptionFinalizationReason.crashRecovery.rawValue, stretch.from,
      ]
    }
    return ("backendSynced = 0 AND (\(sql))", arguments)
  }

  /// Whether a statement of the chat would read one that is still in the database, because its last
  /// words are to come or its file could not be written.
  static func isReached(by statement: String, in db: Database) throws -> Bool {
    let statement = statement.lowercased()
    guard statement.contains("transcription_") || statement.contains("live_notes"),
      try db.tableExists(sessionTable),
      try db.columns(in: sessionTable).contains(where: { $0.name == "signedOutStretch" })
    else { return false }
    let waiting = Self.waiting()
    return try Bool.fetchOne(
      db, sql: "SELECT EXISTS (SELECT 1 FROM transcription_sessions WHERE \(waiting.sql))",
      arguments: waiting.arguments) ?? true
  }

  /// Runs on every open of the database, before anything else can read it, and again later in case
  /// something failed. Safe to repeat after a crash: the file has the same name every time, and the
  /// rows go only once it is on disk. One that cannot be moved is still never uploaded.
  ///
  /// `unfinished` are the capture attempts whose last words are still to come. They need their row,
  /// so it goes with a later pass.
  func setAside(
    from database: DatabasePool, includingRunning: Bool, except unfinished: Set<String>,
    history: SignInHistory = SignInHistory()
  ) {
    for id in ids where id.hasSuffix(Self.keptSuffix) {
      attempt("bring back") {
        let contents = try read(file(id))
        _ = try database.write { try restore(contents, into: $0) }
        try forget(file(id), in: database)
      }
    }
    let waiting = Self.waiting(history)
    var sessions: [Int64] = []
    attempt("find") {
      sessions = try database.read {
        try TranscriptionSessionRecord.fetchAll(
          $0, sql: "SELECT * FROM transcription_sessions WHERE \(waiting.sql) AND (? OR status != 'recording')",
          arguments: waiting.arguments + [includingRunning])
      }.filter { !unfinished.contains($0.captureAttemptId ?? "") }.compactMap(\.id)
    }
    for id in sessions {
      attempt("set aside") { try database.write { try setAside(session: id, $0) } }
    }
    if !sessions.isEmpty { log("SignedOutRecordings: \(sessions.count) recordings wait for an answer") }
  }

  private func attempt(_ step: String, _ work: () throws -> Void) {
    do { try work() } catch { logError("SignedOutRecordings: Could not \(step) a recording", error: error) }
  }

  private func setAside(session id: Int64, _ db: Database) throws {
    guard let record = try TranscriptionSessionRecord.fetchOne(db, key: id),
      let row = try Row.fetchOne(db, sql: "SELECT * FROM transcription_sessions WHERE id = ?", arguments: [id])
    else { return }
    let words = try Row.fetchOne(
      db, sql: "SELECT COUNT(*) AS count, MAX(endTime) AS last FROM transcription_segments WHERE sessionId = ?",
      arguments: [id])
    let count: Int = words?["count"] ?? 0
    let lastWord: Double? = words?["last"]
    if count > 0 {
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
      let seconds = record.finishedAt?.timeIntervalSince(record.startedAt) ?? lastWord ?? 0
      try write(contents, to: file("\(id)-\(start)-\(Int64(max(seconds, 1).rounded()))"))
    }
    try TranscriptionSessionRecord.deleteOne(db, key: id)
  }

  private func write(_ contents: Contents, to file: URL) throws {
    let data = try JSONEncoder().encode(contents)
    try FileManager.default.createDirectory(
      at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
    // Only one pass at a time gets here, inside the database's one writer. What is there is from a crash.
    let draft = file.appendingPathExtension("draft")
    if unlink(draft.path) != 0, errno != ENOENT { throw POSIXError.current }
    do {
      try Self.synchronize(open(draft.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)) {
        try $0.write(contentsOf: data)
      }
      guard rename(draft.path, file.path) == 0 else { throw POSIXError.current }
    } catch {
      unlink(draft.path)
      throw error
    }
    try Self.synchronize(open(directory.path, O_RDONLY))
  }

  private static func synchronize(_ descriptor: Int32, after work: (FileHandle) throws -> Void = { _ in }) throws {
    guard descriptor >= 0 else { throw POSIXError.current }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    try work(handle)
    try handle.synchronize()
    try handle.close()
  }

  private func read(_ file: URL) throws -> Contents {
    try JSONDecoder().decode(Contents.self, from: Data(contentsOf: file))
  }

  // MARK: - The answer

  func delete(_ id: String, in database: DatabasePool) async throws {
    // Its row is still there when it could not be taken out after the file was written.
    if let contents = try? read(file(id)) {
      try await database.write { db in
        if let left = try stored(contents, db)?.id { try TranscriptionSessionRecord.deleteOne(db, key: left) }
      }
    }
    try FileManager.default.removeItem(at: file(id))
  }

  /// The recording's new row. The answer is on disk first, so a crash cannot ask again.
  func keep(_ id: String, in database: DatabasePool) async throws -> TranscriptionSessionRecord? {
    let contents = try read(file(id))
    let kept = try file(id + Self.keptSuffix)
    try FileManager.default.moveItem(at: file(id), to: kept)
    let record: TranscriptionSessionRecord?
    do {
      record = try await database.write { try restore(contents, into: $0) }
    } catch {
      let row = try? await database.read { try stored(contents, $0) }
      // `setAside` may have brought it back meanwhile. Then it must not be asked about again.
      guard let row, row.signedOutStretch == Self.answered else {
        try? FileManager.default.moveItem(at: kept, to: file(id))
        throw error
      }
      record = row
    }
    // `setAside` may have done all of this meanwhile, and takes care of a file that stays.
    attempt("finish keeping") { try forget(kept, in: database) }
    return record
  }

  /// The row must survive a power loss before its file may go.
  private func forget(_ kept: URL, in database: DatabasePool) throws {
    guard FileManager.default.fileExists(atPath: kept.path) else { return }
    let busy = try database.writeWithoutTransaction { try Int.fetchOne($0, sql: "PRAGMA wal_checkpoint(FULL)") }
    guard busy == 0 else { throw DatabaseError(resultCode: .SQLITE_BUSY) }
    try FileManager.default.removeItem(at: kept)
  }

  /// The recording's row, if the database has it: the old one, or the one it came back as.
  private func stored(_ contents: Contents, _ db: Database) throws -> TranscriptionSessionRecord? {
    try TranscriptionSessionRecord.fetchOne(
      db, sql: "SELECT * FROM transcription_sessions WHERE clientConversationId = ? OR (id = ? AND startedAt = ?)",
      arguments: [contents.session["clientConversationId"], contents.session["id"], contents.session["startedAt"]])
  }

  private func restore(_ kept: Contents, into db: Database) throws -> TranscriptionSessionRecord? {
    if var record = try stored(kept, db) {
      record.signedOutStretch = Self.answered
      try record.update(db)
      return record
    }
    var contents = kept
    contents.session["signedOutStretch"] = .text(Self.answered)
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
      try Dictionary(lastWriteWins: row.map { column, value in (column, try Value(value)) })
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
  static func waitsForAnswer(_ id: Int64, in db: Database) throws -> Bool {
    let barred = SignedOutRecordings.barred()
    return try !TranscriptionSessionRecord.filter(key: id)
      .filter(sql: barred.sql, arguments: barred.arguments).isEmpty(db)
  }

  func waitsForAnswer(id: Int64) async throws -> Bool {
    try await ensureInitialized().read { try Self.waitsForAnswer(id, in: $0) }
  }

  /// The folder and the database of one and the same account, the one this work was started for.
  private func openSignedOutRecordings() async throws -> (recordings: SignedOutRecordings, database: DatabasePool) {
    let database = try await ensureInitialized()
    guard let recordings = await RewindDatabase.shared.signedOutRecordings(in: database),
      recordings.owner == RecordingOwnerScope.binding
    else { throw CancellationError() }
    return (recordings, database)
  }

  /// An account can come back without its database being opened again.
  func setAsideSignedOutRecordings() async throws {
    let (recordings, database) = try await openSignedOutRecordings()
    await recordings.setAside(from: database, includingRunning: false, except: AppState.pendingCaptureStops)
  }

  func signedOutRecordings() async throws -> [SignedOutRecordings.Item] {
    try await setAsideSignedOutRecordings()
    return try await openSignedOutRecordings().recordings.items
  }

  func deleteSignedOutRecording(_ id: String) async throws {
    let (recordings, database) = try await openSignedOutRecordings()
    try await recordings.delete(id, in: database)
  }

  /// Put the recording back; from here on it is saved like any other. Returns its row.
  func keepSignedOutRecording(_ id: String) async throws -> Int64 {
    let (recordings, database) = try await openSignedOutRecordings()
    guard let record = try await recordings.keep(id, in: database), let sessionId = record.id
    else { throw TranscriptionStorageError.sessionNotFound }
    // It was still running when the app ended.
    if record.status == .recording { try await finishSession(id: sessionId, reason: .crashRecovery) }
    return sessionId
  }
}

extension POSIXError {
  fileprivate static var current: POSIXError { POSIXError(Code(rawValue: errno) ?? .EIO) }
}
