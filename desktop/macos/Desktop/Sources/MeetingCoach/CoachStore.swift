import Foundation
import GRDB
import OmiSupport

// Owns the private coach's owner-only, backup-excluded SQLite store.
// Accepting, linking and editing are idempotent and revision-checked; erase removes every file.

enum CoachStoreError: Error, Equatable {
  case notFound
  case notPending
  case invalidDate
}

/// Result of a write guarded by the task revision the user (or the local agent) last saw.
enum CoachRevisionResult: Equatable, Sendable {
  case applied(CoachTask)
  /// The task changed after the preview was made; the caller must show `current`.
  case stale(current: CoachTask)
  case missing
}

struct CoachEvidenceHit: Identifiable, Equatable, Sendable {
  let id: String
  let kind: CoachSourceKind
  let meetingId: String?
  let label: String
  let text: String
  let at: Date
}

struct CoachProposal: Equatable, Sendable {
  var evidenceId: String
  var quote: String
  var title: String
  var owner: String
  var dueDate: String?
}

enum CoachTaskList: String, CaseIterable, Sendable {
  case today
  case upcoming
  case unscheduled
  case completed

  var title: String {
    switch self {
    case .today: "Today"
    case .upcoming: "Upcoming"
    case .unscheduled: "Unscheduled"
    case .completed: "Completed"
    }
  }

  func contains(_ task: CoachTask, today: String) -> Bool {
    switch self {
    case .completed: return task.completedAt != nil
    case .today: return task.completedAt == nil && (task.dueDate.map { $0 <= today } ?? false)
    case .upcoming: return task.completedAt == nil && (task.dueDate.map { $0 > today } ?? false)
    case .unscheduled: return task.completedAt == nil && task.dueDate == nil
    }
  }
}

/// The single store of the private workspace: meetings, approved evidence, local chat
/// and tasks. It is an unauthenticated workspace of its own, never a copy of an Omi
/// account, so nothing here is queued for delivery.
final class CoachStore: Sendable {
  let directory: URL
  private let dbQueue: DatabaseQueue

  static let databaseFileName = "coach.sqlite"

  /// `<named bundle data root>/Private`. The bundle ID makes the root isolated even
  /// when Finder relaunches the app without launcher variables.
  static func defaultDirectory() -> URL {
    DesktopLocalProfile.applicationSupportURL().appendingPathComponent("Private", isDirectory: true)
  }

  init(directory: URL) throws {
    self.directory = directory
    try Self.prepareDirectory(directory)
    var configuration = Configuration()
    configuration.prepareDatabase { db in
      // Deleted session text must not linger in free pages.
      try db.execute(sql: "PRAGMA secure_delete = ON")
    }
    let path = directory.appendingPathComponent(Self.databaseFileName).path
    dbQueue = try DatabaseQueue(path: path, configuration: configuration)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path)
    try Self.migrator.migrate(dbQueue)
  }

  /// Owner-only directory, excluded from backup and Spotlight. Journals are created
  /// beside the database, inside this directory, so they inherit the same boundary.
  static func prepareDirectory(_ url: URL) throws {
    let fileManager = FileManager.default
    let parent = url.deletingLastPathComponent()
    try fileManager.createDirectory(
      at: parent, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    try fileManager.createDirectory(
      at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    for directory in [parent, url] {
      try fileManager.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
      var values = URLResourceValues()
      values.isExcludedFromBackup = true
      var mutable = directory
      try mutable.setResourceValues(values)
    }
    let marker = url.appendingPathComponent(".metadata_never_index")
    if !fileManager.fileExists(atPath: marker.path) {
      fileManager.createFile(atPath: marker.path, contents: nil, attributes: [.posixPermissions: 0o600])
    }
  }

  func close() throws {
    try dbQueue.close()
  }

  private static var migrator: DatabaseMigrator {
    var migrator = DatabaseMigrator()
    migrator.registerMigration("v1") { db in
      try db.create(table: "meeting") { t in
        t.primaryKey("id", .text)
        t.column("title", .text).notNull()
        t.column("style", .text).notNull()
        t.column("goal", .text).notNull()
        t.column("examples", .text).notNull()
        t.column("startedAt", .datetime).notNull()
        t.column("endedAt", .datetime)
        t.column("state", .text).notNull()
        t.column("usesMicrophone", .boolean).notNull()
        t.column("usesSystemAudio", .boolean).notNull()
        t.column("extractionCursor", .integer).notNull()
        t.column("extraction", .text).notNull()
      }
      try db.create(table: "segment") { t in
        t.primaryKey("id", .text)
        t.column("meetingId", .text).notNull().indexed().references("meeting", onDelete: .cascade)
        t.column("seq", .integer).notNull()
        t.column("channel", .text).notNull()
        t.column("startOffset", .double).notNull()
        t.column("endOffset", .double).notNull()
        t.column("text", .text).notNull()
        t.column("kind", .text).notNull()
        t.column("committedAt", .datetime).notNull()
      }
      try db.create(table: "candidate") { t in
        t.primaryKey("id", .text)
        t.column("sourceKey", .text).notNull()
        t.column("sourceKind", .text).notNull()
        t.column("meetingId", .text).indexed()
        t.column("evidenceId", .text).notNull()
        t.column("sourceLabel", .text).notNull()
        t.column("quote", .text).notNull()
        t.column("title", .text).notNull()
        t.column("owner", .text).notNull()
        t.column("dueDate", .text)
        t.column("fingerprint", .text).notNull()
        t.column("state", .text).notNull()
        t.column("taskId", .text)
        t.column("capturedAt", .datetime).notNull()
        t.column("createdAt", .datetime).notNull()
        t.uniqueKey(["sourceKey", "fingerprint"])
      }
      try db.create(table: "task") { t in
        t.primaryKey("id", .text)
        t.column("title", .text).notNull()
        t.column("owner", .text).notNull()
        t.column("dueDate", .text)
        t.column("completedAt", .datetime)
        t.column("createdAt", .datetime).notNull()
        t.column("updatedAt", .datetime).notNull()
        t.column("revision", .integer).notNull()
        t.column("sourceKind", .text)
        t.column("meetingId", .text).indexed()
        t.column("evidenceId", .text)
        t.column("sourceLabel", .text)
        t.column("sourceQuote", .text)
        t.column("sourceCapturedAt", .datetime)
        t.column("sourceRemoved", .boolean).notNull()
      }
      try db.create(table: "chatMessage") { t in
        t.primaryKey("id", .text)
        t.column("role", .text).notNull()
        t.column("text", .text).notNull()
        t.column("citations", .text).notNull()
        t.column("createdAt", .datetime).notNull()
      }
    }
    return migrator
  }

  // MARK: - Meetings

  func createMeeting(
    style: CoachSessionStyle, goal: String, examples: String, microphone: Bool, systemAudio: Bool,
    now: Date = Date()
  ) throws -> CoachMeeting {
    let formatter = DateFormatter()
    formatter.dateStyle = .medium
    formatter.timeStyle = .short
    let meeting = CoachMeeting(
      id: UUID().uuidString, title: "\(style.title) \(formatter.string(from: now))", style: style, goal: goal,
      examples: examples, startedAt: now, endedAt: nil, state: .active, usesMicrophone: microphone,
      usesSystemAudio: systemAudio, extractionCursor: 0, extraction: .notProcessed)
    return try dbQueue.write { db in try meeting.inserted(db) }
  }

  /// Sessions left `active` by a crash reopen as interrupted, with their saved text.
  @discardableResult
  func markActiveMeetingsInterrupted(now: Date = Date()) throws -> Int {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE meeting SET state = ?, endedAt = COALESCE(endedAt, ?) WHERE state = ?",
        arguments: [CoachMeetingState.interrupted.rawValue, now, CoachMeetingState.active.rawValue])
      return db.changesCount
    }
  }

  func endMeeting(id: String, now: Date = Date()) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE meeting SET state = ?, endedAt = ? WHERE id = ? AND state = ?",
        arguments: [CoachMeetingState.ended.rawValue, now, id, CoachMeetingState.active.rawValue])
    }
  }

  func meetings() throws -> [CoachMeeting] {
    try dbQueue.read { db in try CoachMeeting.order(Column("startedAt").desc).fetchAll(db) }
  }

  func meeting(id: String) throws -> CoachMeeting? {
    try dbQueue.read { db in try CoachMeeting.fetchOne(db, key: id) }
  }

  func setExtraction(meetingId: String, state: CoachExtractionState) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE meeting SET extraction = ? WHERE id = ?", arguments: [state.rawValue, meetingId])
    }
  }

  // MARK: - Segments

  /// Persists one committed turn before any consumer hears about it.
  func insertSegment(
    meetingId: String, id: String, channel: CoachChannel, start: Double, end: Double, text: String,
    kind: CoachSegmentKind, now: Date = Date()
  ) throws -> CoachSegment {
    try dbQueue.write { db in
      let seq =
        try Int.fetchOne(
          db, sql: "SELECT COALESCE(MAX(seq), -1) + 1 FROM segment WHERE meetingId = ?", arguments: [meetingId])
        ?? 0
      let segment = CoachSegment(
        id: id, meetingId: meetingId, seq: seq, channel: channel, startOffset: start, endOffset: end, text: text,
        kind: kind, committedAt: now)
      return try segment.inserted(db)
    }
  }

  /// Duplicate policy promoted the system-audio copy over a microphone echo; the
  /// segment keeps its ID and position so citations stay valid.
  func replaceSegment(id: String, channel: CoachChannel, start: Double, end: Double, text: String) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE segment SET channel = ?, startOffset = ?, endOffset = ?, text = ? WHERE id = ?",
        arguments: [channel.rawValue, start, end, text, id])
    }
  }

  func segments(meetingId: String) throws -> [CoachSegment] {
    try dbQueue.read { db in
      try CoachSegment.filter(Column("meetingId") == meetingId).order(Column("seq")).fetchAll(db)
    }
  }

  // MARK: - Proposals

  /// Commits one extraction batch: new proposals and the advanced cursor land together,
  /// so an interrupted extraction resumes from the last committed batch.
  func commitMeetingBatch(meetingId: String, cursor: Int, proposals: [CoachProposal], now: Date = Date())
    throws -> Int
  {
    try dbQueue.write { db in
      guard let meeting = try CoachMeeting.fetchOne(db, key: meetingId) else { throw CoachStoreError.notFound }
      var inserted = 0
      for proposal in proposals {
        let candidate = CoachCandidate(
          id: UUID().uuidString, sourceKey: "meeting:\(meetingId)", sourceKind: .meeting, meetingId: meetingId,
          evidenceId: proposal.evidenceId, sourceLabel: meeting.title, quote: proposal.quote, title: proposal.title,
          owner: proposal.owner, dueDate: proposal.dueDate, fingerprint: CoachText.normalized(proposal.quote),
          state: .pending, taskId: nil, capturedAt: now, createdAt: now)
        inserted += try Self.insertIgnoringDuplicate(candidate, db: db) ? 1 : 0
      }
      try db.execute(
        sql: "UPDATE meeting SET extractionCursor = MAX(extractionCursor, ?) WHERE id = ?",
        arguments: [cursor, meetingId])
      return inserted
    }
  }

  /// Chat-window proposals dedup per chat app, so the same bubble seen again in a later
  /// frame, selection, or launch never resurfaces, including after dismissal.
  func insertChatProposals(
    appKey: String, sourceLabel: String, captureId: String, capturedAt: Date, proposals: [CoachProposal],
    isCurrent: () -> Bool = { true }
  ) throws -> Int {
    try dbQueue.write { db in
      // A revoked source must not insert a late quote: re-check inside the write.
      guard isCurrent() else { return 0 }
      var inserted = 0
      for proposal in proposals {
        let candidate = CoachCandidate(
          id: UUID().uuidString, sourceKey: "chat:\(appKey)", sourceKind: .chat, meetingId: nil,
          evidenceId: captureId, sourceLabel: sourceLabel, quote: proposal.quote, title: proposal.title,
          owner: proposal.owner, dueDate: proposal.dueDate, fingerprint: CoachText.normalized(proposal.quote),
          state: .pending, taskId: nil, capturedAt: capturedAt, createdAt: Date())
        inserted += try Self.insertIgnoringDuplicate(candidate, db: db) ? 1 : 0
      }
      return inserted
    }
  }

  func knownChatFingerprints(appKey: String) throws -> Set<String> {
    try dbQueue.read { db in
      Set(
        try String.fetchAll(
          db, sql: "SELECT fingerprint FROM candidate WHERE sourceKey = ?", arguments: ["chat:\(appKey)"]))
    }
  }

  private static func insertIgnoringDuplicate(_ candidate: CoachCandidate, db: Database) throws -> Bool {
    guard !candidate.fingerprint.isEmpty else { return false }
    let exists =
      try Bool.fetchOne(
        db, sql: "SELECT EXISTS(SELECT 1 FROM candidate WHERE sourceKey = ? AND fingerprint = ?)",
        arguments: [candidate.sourceKey, candidate.fingerprint]) ?? false
    guard !exists else { return false }
    _ = try candidate.inserted(db)
    return true
  }

  func candidates(state: CoachCandidateState) throws -> [CoachCandidate] {
    try dbQueue.read { db in
      try CoachCandidate.filter(Column("state") == state.rawValue).order(Column("createdAt")).fetchAll(db)
    }
  }

  func candidates(meetingId: String) throws -> [CoachCandidate] {
    try dbQueue.read { db in try CoachCandidate.filter(Column("meetingId") == meetingId).fetchAll(db) }
  }

  /// Inserts exactly one task and marks the proposal accepted in one transaction.
  /// Repeating the call (double-click, retry, crash recovery) returns the same task.
  @discardableResult
  func accept(candidateId: String, title: String, owner: String, dueDate: String?, now: Date = Date()) throws
    -> String
  {
    if let dueDate, CoachDay.date(from: dueDate) == nil { throw CoachStoreError.invalidDate }
    return try dbQueue.write { db in
      guard var candidate = try CoachCandidate.fetchOne(db, key: candidateId) else { throw CoachStoreError.notFound }
      if candidate.state == .accepted, let taskId = candidate.taskId { return taskId }
      guard candidate.state == .pending else { throw CoachStoreError.notPending }
      let task = CoachTask(
        id: UUID().uuidString, title: title, owner: owner, dueDate: dueDate, completedAt: nil, createdAt: now,
        updatedAt: now, revision: 1, sourceKind: candidate.sourceKind, meetingId: candidate.meetingId,
        evidenceId: candidate.evidenceId, sourceLabel: candidate.sourceLabel, sourceQuote: candidate.quote,
        sourceCapturedAt: candidate.capturedAt, sourceRemoved: false)
      _ = try task.inserted(db)
      candidate.state = .accepted
      candidate.taskId = task.id
      candidate.title = title
      candidate.owner = owner
      candidate.dueDate = dueDate
      try candidate.update(db)
      return task.id
    }
  }

  /// Marks the proposal as covered by an existing task instead of creating a new row.
  func link(candidateId: String, toTask taskId: String) throws {
    try dbQueue.write { db in
      guard var candidate = try CoachCandidate.fetchOne(db, key: candidateId) else { throw CoachStoreError.notFound }
      guard try CoachTask.exists(db, key: taskId) else { throw CoachStoreError.notFound }
      guard candidate.state == .pending else { return }
      candidate.state = .accepted
      candidate.taskId = taskId
      try candidate.update(db)
    }
  }

  /// Keeps only the fingerprint so rereading the same screen cannot raise it again;
  /// the quote and title are cleared because the owner rejected them.
  func dismiss(candidateId: String) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE candidate SET state = ?, quote = '', title = '', owner = '' WHERE id = ? AND state = ?",
        arguments: [CoachCandidateState.dismissed.rawValue, candidateId, CoachCandidateState.pending.rawValue])
    }
  }

  // MARK: - Tasks

  func tasks() throws -> [CoachTask] {
    try dbQueue.read { db in
      try CoachTask.order(Column("dueDate").ascNullsLast, Column("createdAt")).fetchAll(db)
    }
  }

  func task(id: String) throws -> CoachTask? {
    try dbQueue.read { db in try CoachTask.fetchOne(db, key: id) }
  }

  func createTask(title: String, owner: String, dueDate: String?, now: Date = Date()) throws -> CoachTask {
    if let dueDate, CoachDay.date(from: dueDate) == nil { throw CoachStoreError.invalidDate }
    let task = CoachTask(
      id: UUID().uuidString, title: title, owner: owner, dueDate: dueDate, completedAt: nil, createdAt: now,
      updatedAt: now, revision: 1, sourceKind: nil, meetingId: nil, evidenceId: nil, sourceLabel: nil,
      sourceQuote: nil, sourceCapturedAt: nil, sourceRemoved: false)
    return try dbQueue.write { db in try task.inserted(db) }
  }

  /// Applies `change` only if the task is still at `expectedRevision`.
  func updateTask(
    id: String, expectedRevision: Int, now: Date = Date(), _ change: (inout CoachTask) -> Void
  ) throws -> CoachRevisionResult {
    try dbQueue.write { db in
      guard var task = try CoachTask.fetchOne(db, key: id) else { return .missing }
      guard task.revision == expectedRevision else { return .stale(current: task) }
      change(&task)
      if let dueDate = task.dueDate, CoachDay.date(from: dueDate) == nil { throw CoachStoreError.invalidDate }
      task.id = id
      task.revision = expectedRevision + 1
      task.updatedAt = now
      try task.update(db)
      return .applied(task)
    }
  }

  /// Returns the removed row so the UI can offer undo.
  func deleteTask(id: String) throws -> CoachTask? {
    try dbQueue.write { db in
      guard let task = try CoachTask.fetchOne(db, key: id) else { return nil }
      try task.delete(db)
      return task
    }
  }

  func restoreTask(_ task: CoachTask) throws {
    try dbQueue.write { db in _ = try task.inserted(db, onConflict: .ignore) }
  }

  // MARK: - Evidence search

  /// Literal search over retained local text with bound parameters. Dismissed proposals
  /// are excluded: the owner already said they are not commitments.
  func searchEvidence(terms: [String], meetingId: String?, limit: Int = 5) throws -> [CoachEvidenceHit] {
    let cleaned = Array(Set(terms.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { $0.count >= 2 }))
      .prefix(8)
    guard !cleaned.isEmpty else { return [] }
    let patterns = cleaned.map { "%" + Self.escapeLike($0) + "%" }
    let like = Array(repeating: "text LIKE ? ESCAPE '\\'", count: patterns.count).joined(separator: " OR ")
    let quoteLike = like.replacingOccurrences(of: "text LIKE", with: "quote LIKE")
    return try dbQueue.read { db in
      var segmentSQL = """
        SELECT segment.id, segment.meetingId, segment.text, segment.committedAt, meeting.title
        FROM segment JOIN meeting ON meeting.id = segment.meetingId
        WHERE segment.kind = 'speech' AND (\(like))
        """
      var segmentArguments = StatementArguments(patterns)
      if let meetingId {
        segmentSQL += " AND segment.meetingId = ?"
        segmentArguments += [meetingId]
      }
      segmentSQL += " ORDER BY segment.committedAt DESC LIMIT 50"
      var hits = try Row.fetchAll(db, sql: segmentSQL, arguments: segmentArguments).map { row in
        CoachEvidenceHit(
          id: row[0], kind: .meeting, meetingId: row[1], label: row[4], text: row[2], at: row[3])
      }
      if meetingId == nil {
        let chatSQL = """
          SELECT id, quote, capturedAt, sourceLabel FROM candidate
          WHERE sourceKind = 'chat' AND state != 'dismissed' AND (\(quoteLike))
          ORDER BY capturedAt DESC LIMIT 50
          """
        hits += try Row.fetchAll(db, sql: chatSQL, arguments: StatementArguments(patterns)).map { row in
          CoachEvidenceHit(id: row[0], kind: .chat, meetingId: nil, label: row[3], text: row[1], at: row[2])
        }
      }
      let lowered = cleaned.map { $0.lowercased() }
      func score(_ hit: CoachEvidenceHit) -> Int {
        let text = hit.text.lowercased()
        return lowered.filter { text.contains($0) }.count
      }
      return
        hits
        .sorted { (score($0), $0.at) > (score($1), $1.at) }
        .prefix(limit)
        .map { $0 }
    }
  }

  func evidence(id: String) throws -> CoachEvidenceHit? {
    try dbQueue.read { db in
      if let row = try Row.fetchOne(
        db,
        sql: """
          SELECT segment.id, segment.meetingId, segment.text, segment.committedAt, meeting.title
          FROM segment JOIN meeting ON meeting.id = segment.meetingId WHERE segment.id = ?
          """, arguments: [id])
      {
        return CoachEvidenceHit(id: row[0], kind: .meeting, meetingId: row[1], label: row[4], text: row[2], at: row[3])
      }
      if let candidate = try CoachCandidate.fetchOne(db, key: id), candidate.sourceKind == .chat {
        return CoachEvidenceHit(
          id: candidate.id, kind: .chat, meetingId: nil, label: candidate.sourceLabel, text: candidate.quote,
          at: candidate.capturedAt)
      }
      return nil
    }
  }

  private static func escapeLike(_ term: String) -> String {
    term.replacingOccurrences(of: "\\", with: "\\\\")
      .replacingOccurrences(of: "%", with: "\\%")
      .replacingOccurrences(of: "_", with: "\\_")
  }

  // MARK: - Local chat

  func chatMessages() throws -> [CoachChatMessage] {
    try dbQueue.read { db in try CoachChatMessage.order(Column("createdAt")).fetchAll(db) }
  }

  @discardableResult
  func appendChatMessage(role: CoachChatRole, text: String, citations: [String] = [], now: Date = Date()) throws
    -> CoachChatMessage
  {
    let message = CoachChatMessage(
      id: UUID().uuidString, role: role, text: text, citations: citations.joined(separator: "\n"), createdAt: now)
    return try dbQueue.write { db in try message.inserted(db) }
  }

  func clearChat() throws {
    _ = try dbQueue.write { db in try CoachChatMessage.deleteAll(db) }
  }

  // MARK: - Deletion

  /// Removes the session's text, its proposals and their quotes. Accepted tasks stay as
  /// user-owned records marked Source Removed.
  func deleteMeeting(id: String) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE task SET sourceRemoved = 1, sourceQuote = NULL, evidenceId = NULL WHERE meetingId = ?",
        arguments: [id])
      try db.execute(sql: "DELETE FROM candidate WHERE meetingId = ?", arguments: [id])
      try db.execute(sql: "DELETE FROM meeting WHERE id = ?", arguments: [id])
    }
  }

  /// Removes the whole private directory, database journals included.
  static func erase(directory: URL) throws {
    guard FileManager.default.fileExists(atPath: directory.path) else { return }
    try FileManager.default.removeItem(at: directory)
  }
}
