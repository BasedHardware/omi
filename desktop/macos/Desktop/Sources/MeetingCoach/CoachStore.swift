import Foundation
import GRDB
import OmiSupport

// Owns the private coach's owner-only, backup-excluded SQLite store.
// Accepting, linking and editing are idempotent and revision-checked; erase removes every file.

enum CoachStoreError: Error, Equatable {
  case notFound
  case notPending
  case invalidDate
  case invalidPersonaField(CoachPersonaField)
}

enum CoachPersonaApprovalResult: Equatable, Sendable {
  case approved(CoachPersona, CoachPersonaProposal)
  case dismissed(CoachPersonaProposal)
  case conflict(currentValue: String, proposal: CoachPersonaProposal)
  case noOp(CoachPersonaProposal)
  case sourceRemoved(CoachPersonaProposal)
  case missing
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
  var canonicalCandidateId: String? = nil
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

  init(directory: URL, upToMigration: String? = nil) throws {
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
    if let upToMigration {
      try Self.migrator.migrate(dbQueue, upTo: upToMigration)
    } else {
      try Self.migrator.migrate(dbQueue)
    }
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
    migrator.registerMigration("v2") { db in
      try db.alter(table: "candidate") { t in
        t.add(column: "canonicalCandidateId", .text).indexed().references("candidate", onDelete: .setNull)
      }
      try db.create(table: "task_source") { t in
        t.primaryKey("id", .text)
        t.column("taskId", .text).notNull().indexed().references("task", onDelete: .cascade)
        t.column("candidateId", .text).indexed().references("candidate", onDelete: .setNull)
        t.column("sourceKind", .text).notNull()
        t.column("meetingId", .text).indexed()
        t.column("evidenceId", .text)
        t.column("sourceLabel", .text).notNull()
        t.column("sourceQuote", .text)
        t.column("sourceCapturedAt", .datetime).notNull()
        t.column("sourceRemoved", .boolean).notNull().defaults(to: false)
        t.uniqueKey(["taskId", "candidateId"])
      }
      try db.execute(
        sql: """
          INSERT OR IGNORE INTO task_source (
            id, taskId, candidateId, sourceKind, meetingId, evidenceId,
            sourceLabel, sourceQuote, sourceCapturedAt, sourceRemoved
          )
          SELECT
            COALESCE(
              'cand:' || (SELECT candidate.id FROM candidate WHERE candidate.taskId = task.id ORDER BY candidate.createdAt LIMIT 1),
              'task:' || task.id
            ),
            task.id,
            (SELECT candidate.id FROM candidate WHERE candidate.taskId = task.id ORDER BY candidate.createdAt LIMIT 1),
            COALESCE(task.sourceKind, 'chat'),
            task.meetingId,
            task.evidenceId,
            COALESCE(task.sourceLabel, ''),
            task.sourceQuote,
            COALESCE(task.sourceCapturedAt, task.createdAt),
            task.sourceRemoved
          FROM task
          WHERE task.sourceLabel IS NOT NULL OR task.sourceQuote IS NOT NULL OR task.sourceRemoved = 1
          """)
    }
    migrator.registerMigration("v3") { db in
      try db.create(table: "recap") { t in
        t.primaryKey("id", .text)
        t.column("meetingId", .text).notNull().unique().references("meeting", onDelete: .cascade)
        t.column("summary", .text).notNull()
        t.column("citations", .text).notNull().defaults(to: "")
        t.column("decisions", .text).notNull()
        t.column("openQuestions", .text).notNull()
        t.column("createdAt", .datetime).notNull()
      }
    }
    migrator.registerMigration("v4") { db in
      try db.create(table: "persona") { t in
        t.primaryKey("id", .text)
        t.column("role", .text).notNull().defaults(to: "")
        t.column("stack", .text).notNull().defaults(to: "")
        t.column("responsibilities", .text).notNull().defaults(to: "")
        t.column("goals", .text).notNull().defaults(to: "")
        t.column("updatedAt", .datetime).notNull()
      }
      try db.create(table: "persona_proposal") { t in
        t.primaryKey("id", .text)
        t.column("meetingId", .text).notNull().indexed()
        t.column("turnId", .text).notNull()
        t.column("field", .text).notNull()
        t.column("baseValue", .text).notNull()
        t.column("proposedText", .text).notNull()
        t.column("quote", .text).notNull()
        t.column("state", .text).notNull()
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
      let sourceKey = "meeting:\(meetingId)"
      var inserted = 0
      for proposal in proposals {
        let canonical = try Self.resolveCanonicalId(
          proposal.canonicalCandidateId, sourceKey: sourceKey, legacyAppKey: nil, sourceLabel: meeting.title, db: db)
        let candidate = CoachCandidate(
          id: UUID().uuidString, sourceKey: sourceKey, sourceKind: .meeting, meetingId: meetingId,
          evidenceId: proposal.evidenceId, sourceLabel: meeting.title, quote: proposal.quote, title: proposal.title,
          owner: proposal.owner, dueDate: proposal.dueDate, fingerprint: CoachText.normalized(proposal.quote),
          state: .pending, taskId: nil, canonicalCandidateId: canonical, capturedAt: now, createdAt: now)
        inserted += try Self.insertIgnoringDuplicate(candidate, legacyAppKey: nil, db: db) ? 1 : 0
      }
      try db.execute(
        sql: "UPDATE meeting SET extractionCursor = MAX(extractionCursor, ?) WHERE id = ?",
        arguments: [cursor, meetingId])
      return inserted
    }
  }

  /// Chat-window proposals dedup per chat room (with legacy app-level fallback only when the
  /// stored sourceLabel matches the same room or is roomless), so the same bubble in the same
  /// room never resurfaces, while an identical line in another room is still proposed.
  func insertChatProposals(
    appKey: String, roomTitle: String = "", sourceLabel: String, captureId: String, capturedAt: Date,
    proposals: [CoachProposal], isCurrent: () -> Bool = { true }
  ) throws -> Int {
    try dbQueue.write { db in
      // A revoked source must not insert a late quote: re-check inside the write.
      guard isCurrent() else { return 0 }
      let sourceKey = CoachCandidate.chatSourceKey(appBundleID: appKey, roomTitle: roomTitle)
      let legacyKey = "chat:\(appKey)"
      var inserted = 0
      for proposal in proposals {
        let canonical = try Self.resolveCanonicalId(
          proposal.canonicalCandidateId, sourceKey: sourceKey, legacyAppKey: legacyKey, sourceLabel: sourceLabel, db: db
        )
        let candidate = CoachCandidate(
          id: UUID().uuidString, sourceKey: sourceKey, sourceKind: .chat, meetingId: nil,
          evidenceId: captureId, sourceLabel: sourceLabel, quote: proposal.quote, title: proposal.title,
          owner: proposal.owner, dueDate: proposal.dueDate, fingerprint: CoachText.normalized(proposal.quote),
          state: .pending, taskId: nil, canonicalCandidateId: canonical, capturedAt: capturedAt, createdAt: Date())
        inserted += try Self.insertIgnoringDuplicate(candidate, legacyAppKey: legacyKey, db: db) ? 1 : 0
      }
      return inserted
    }
  }

  func knownChatFingerprints(appKey: String, roomTitle: String = "", sourceLabel: String? = nil) throws -> Set<String> {
    let sourceKey = CoachCandidate.chatSourceKey(appBundleID: appKey, roomTitle: roomTitle)
    let legacyKey = "chat:\(appKey)"
    return try dbQueue.read { db in
      let rows = try Row.fetchAll(
        db,
        sql: "SELECT fingerprint, sourceKey, sourceLabel FROM candidate WHERE sourceKey IN (?, ?)",
        arguments: [sourceKey, legacyKey])
      var result = Set<String>()
      for row in rows {
        let fp: String = row[0]
        let rowKey: String = row[1]
        let rowLabel: String = row[2]
        if Self.matchesScope(
          candidateSourceKey: rowKey, candidateSourceLabel: rowLabel,
          sourceKey: sourceKey, legacyAppKey: legacyKey, sourceLabel: sourceLabel)
        {
          result.insert(fp)
        }
      }
      return result
    }
  }

  /// Prior candidates in the same room/meeting scope for local-model semantic deduplication.
  func priorCandidates(
    sourceKey: String, legacyAppKey: String? = nil, sourceLabel: String? = nil, limit: Int = 20
  ) throws -> [CoachPriorCandidate] {
    try dbQueue.read { db in
      let keys = Array(Set(legacyAppKey.map { [$0, sourceKey] } ?? [sourceKey]))
      let placeholders = Array(repeating: "?", count: keys.count).joined(separator: ", ")
      let rows = try CoachCandidate.fetchAll(
        db,
        sql: """
          SELECT * FROM candidate
          WHERE sourceKey IN (\(placeholders)) AND (title != '' OR quote != '' OR fingerprint != '')
          ORDER BY createdAt DESC
          """,
        arguments: StatementArguments(keys))
      return
        rows
        .filter {
          Self.matchesScope(
            candidateSourceKey: $0.sourceKey, candidateSourceLabel: $0.sourceLabel,
            sourceKey: sourceKey, legacyAppKey: legacyAppKey, sourceLabel: sourceLabel)
        }
        .prefix(limit)
        .map {
          CoachPriorCandidate(
            id: $0.id, state: $0.state, title: $0.title,
            quote: $0.quote.isEmpty ? $0.fingerprint : $0.quote)
        }
    }
  }

  /// Returns whether an existing candidate belongs to the target scope.
  /// Exact `sourceKey` matches when the candidate has a room-specific key, or when its `sourceLabel`
  /// matches `sourceLabel` (or is roomless when `sourceLabel` is nil). A v1 legacy app-level
  /// `chat:<app>` row matches a room-specific target only when its stored `sourceLabel` equals `sourceLabel`.
  private static func matchesScope(
    candidateSourceKey: String, candidateSourceLabel: String,
    sourceKey: String, legacyAppKey: String?, sourceLabel: String?
  ) -> Bool {
    if candidateSourceKey == sourceKey {
      guard candidateSourceKey == legacyAppKey else { return true }
      guard let sourceLabel, !sourceLabel.isEmpty else {
        return !candidateSourceLabel.contains(": ")
      }
      return candidateSourceLabel == sourceLabel
    }
    guard let legacyAppKey, candidateSourceKey == legacyAppKey else { return false }
    guard let sourceLabel, !sourceLabel.isEmpty else {
      return !candidateSourceLabel.contains(": ")
    }
    return candidateSourceLabel == sourceLabel
  }

  private static func resolveCanonicalId(
    _ rawId: String?, sourceKey: String, legacyAppKey: String?, sourceLabel: String?, db: Database
  ) throws -> String? {
    guard let rawId, !rawId.isEmpty, let target = try CoachCandidate.fetchOne(db, key: rawId) else { return nil }
    guard
      Self.matchesScope(
        candidateSourceKey: target.sourceKey, candidateSourceLabel: target.sourceLabel,
        sourceKey: sourceKey, legacyAppKey: legacyAppKey, sourceLabel: sourceLabel)
    else { return nil }
    if let rootId = target.canonicalCandidateId,
      let root = try CoachCandidate.fetchOne(db, key: rootId),
      Self.matchesScope(
        candidateSourceKey: root.sourceKey, candidateSourceLabel: root.sourceLabel,
        sourceKey: sourceKey, legacyAppKey: legacyAppKey, sourceLabel: sourceLabel)
    {
      return root.id
    }
    return target.id
  }

  private static func insertIgnoringDuplicate(
    _ candidate: CoachCandidate, legacyAppKey: String?, db: Database
  ) throws -> Bool {
    guard !candidate.fingerprint.isEmpty else { return false }
    let keys = Array(Set(legacyAppKey.map { [candidate.sourceKey, $0] } ?? [candidate.sourceKey]))
    let placeholders = Array(repeating: "?", count: keys.count).joined(separator: ", ")
    let existing = try Row.fetchAll(
      db,
      sql: "SELECT sourceKey, sourceLabel FROM candidate WHERE sourceKey IN (\(placeholders)) AND fingerprint = ?",
      arguments: StatementArguments(keys + [candidate.fingerprint]))
    let isDuplicate = existing.contains { row in
      let rowKey: String = row[0]
      let rowLabel: String = row[1]
      return Self.matchesScope(
        candidateSourceKey: rowKey, candidateSourceLabel: rowLabel,
        sourceKey: candidate.sourceKey, legacyAppKey: legacyAppKey, sourceLabel: candidate.sourceLabel)
    }
    guard !isDuplicate else { return false }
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

  func allCandidates() throws -> [CoachCandidate] {
    try dbQueue.read { db in
      try CoachCandidate.order(Column("createdAt")).fetchAll(db)
    }
  }

  /// Inserts exactly one task and marks the proposal accepted in one transaction.
  /// Repeating the call (double-click, retry, crash recovery) returns the same task.
  @discardableResult
  func accept(candidateId: String, title: String, owner: String, dueDate: String?, now: Date = Date()) throws
    -> String
  {
    let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !cleanTitle.isEmpty else { throw CoachStoreError.notPending }
    if let dueDate, CoachDay.date(from: dueDate) == nil { throw CoachStoreError.invalidDate }
    return try dbQueue.write { db in
      try Self.acceptInTransaction(
        candidateId: candidateId, title: cleanTitle, owner: owner, dueDate: dueDate, now: now, db: db)
    }
  }

  /// Accepts all selected candidate drafts atomically in one transaction.
  /// If both a canonical candidate and its duplicate(s) are accepted (or the canonical candidate
  /// was already accepted earlier), creates the canonical task once and links the duplicates as
  /// additional provenance sources on that same task regardless of input order.
  @discardableResult
  func acceptCandidates(_ drafts: [CoachCandidateDraft], now: Date = Date()) throws -> [String] {
    guard !drafts.isEmpty else { return [] }
    for draft in drafts {
      if draft.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        throw CoachStoreError.notPending
      }
      if let dueDate = draft.dueDate, CoachDay.date(from: dueDate) == nil {
        throw CoachStoreError.invalidDate
      }
    }
    return try dbQueue.write { db in
      var seen = Set<String>()
      var uniqueDrafts: [CoachCandidateDraft] = []
      var draftsById: [String: CoachCandidateDraft] = [:]
      var candidatesById: [String: CoachCandidate] = [:]
      for draft in drafts where seen.insert(draft.candidateId).inserted {
        guard let candidate = try CoachCandidate.fetchOne(db, key: draft.candidateId) else {
          throw CoachStoreError.notFound
        }
        if candidate.state != .pending && !(candidate.state == .accepted && candidate.taskId != nil) {
          throw CoachStoreError.notPending
        }
        uniqueDrafts.append(draft)
        draftsById[draft.candidateId] = draft
        candidatesById[draft.candidateId] = candidate
      }

      // First pass: accept every non-duplicate (or duplicate whose canonical is neither in the batch nor already accepted).
      var taskIdByCandidateId: [String: String] = [:]
      for draft in uniqueDrafts {
        guard let candidate = candidatesById[draft.candidateId] else { continue }
        if let canonicalId = candidate.canonicalCandidateId, canonicalId != candidate.id {
          if draftsById[canonicalId] != nil { continue }
          if let canonical = try CoachCandidate.fetchOne(db, key: canonicalId),
            canonical.state == .accepted, canonical.taskId != nil
          {
            continue
          }
        }
        let cleanTitle = draft.title.trimmingCharacters(in: .whitespacesAndNewlines)
        let taskId = try Self.acceptInTransaction(
          candidateId: draft.candidateId, title: cleanTitle, owner: draft.owner, dueDate: draft.dueDate,
          now: now, db: db)
        taskIdByCandidateId[draft.candidateId] = taskId
      }

      // Second pass: link duplicates whose canonical was accepted in pass 1 or earlier.
      for draft in uniqueDrafts where taskIdByCandidateId[draft.candidateId] == nil {
        guard let candidate = candidatesById[draft.candidateId],
          let canonicalId = candidate.canonicalCandidateId
        else { continue }
        let targetTaskId: String?
        if let batchTaskId = taskIdByCandidateId[canonicalId] {
          targetTaskId = batchTaskId
        } else if let canonical = try CoachCandidate.fetchOne(db, key: canonicalId),
          canonical.state == .accepted
        {
          targetTaskId = canonical.taskId
        } else {
          targetTaskId = nil
        }
        if let targetTaskId {
          try Self.linkInTransaction(
            candidateId: draft.candidateId, taskId: targetTaskId, draft: draft, db: db)
          taskIdByCandidateId[draft.candidateId] = targetTaskId
        } else {
          let cleanTitle = draft.title.trimmingCharacters(in: .whitespacesAndNewlines)
          let taskId = try Self.acceptInTransaction(
            candidateId: draft.candidateId, title: cleanTitle, owner: draft.owner, dueDate: draft.dueDate,
            now: now, db: db)
          taskIdByCandidateId[draft.candidateId] = taskId
        }
      }

      return uniqueDrafts.compactMap { taskIdByCandidateId[$0.candidateId] }
    }
  }

  private static func acceptInTransaction(
    candidateId: String, title: String, owner: String, dueDate: String?, now: Date, db: Database
  ) throws -> String {
    guard var candidate = try CoachCandidate.fetchOne(db, key: candidateId) else { throw CoachStoreError.notFound }
    if candidate.state == .accepted, let taskId = candidate.taskId {
      try Self.insertTaskSource(for: candidate, taskId: taskId, db: db)
      return taskId
    }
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
    try Self.insertTaskSource(for: candidate, taskId: task.id, db: db)
    return task.id
  }

  /// Marks the proposal as covered by an existing task instead of creating a new row,
  /// and records its provenance on the target task so both sources remain visible.
  func link(candidateId: String, toTask taskId: String) throws {
    try dbQueue.write { db in
      try Self.linkInTransaction(candidateId: candidateId, taskId: taskId, draft: nil, db: db)
    }
  }

  private static func linkInTransaction(
    candidateId: String, taskId: String, draft: CoachCandidateDraft?, db: Database
  ) throws {
    guard var candidate = try CoachCandidate.fetchOne(db, key: candidateId) else { throw CoachStoreError.notFound }
    guard var task = try CoachTask.fetchOne(db, key: taskId) else { throw CoachStoreError.notFound }
    if candidate.state == .accepted, candidate.taskId == taskId {
      try Self.insertTaskSource(for: candidate, taskId: taskId, db: db)
      return
    }
    guard candidate.state == .pending else { throw CoachStoreError.notPending }
    candidate.state = .accepted
    candidate.taskId = taskId
    if let draft {
      candidate.title = draft.title.trimmingCharacters(in: .whitespacesAndNewlines)
      candidate.owner = draft.owner
      candidate.dueDate = draft.dueDate
    }
    try candidate.update(db)
    try Self.insertTaskSource(for: candidate, taskId: taskId, db: db)
    if task.sourceLabel == nil && task.sourceQuote == nil {
      task.sourceKind = candidate.sourceKind
      task.meetingId = candidate.meetingId
      task.evidenceId = candidate.evidenceId
      task.sourceLabel = candidate.sourceLabel
      task.sourceQuote = candidate.quote
      task.sourceCapturedAt = candidate.capturedAt
      task.sourceRemoved = false
      try task.update(db)
    }
  }

  private static func insertTaskSource(for candidate: CoachCandidate, taskId: String, db: Database) throws {
    let source = CoachTaskSource(
      id: "cand:\(candidate.id)", taskId: taskId, candidateId: candidate.id, sourceKind: candidate.sourceKind,
      meetingId: candidate.meetingId, evidenceId: candidate.evidenceId, sourceLabel: candidate.sourceLabel,
      sourceQuote: candidate.quote, sourceCapturedAt: candidate.capturedAt, sourceRemoved: false)
    _ = try source.inserted(db, onConflict: .ignore)
  }

  /// Unlinks a model-suggested duplicate so it returns to a top-level pending card in Review.
  func detachDuplicate(candidateId: String) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE candidate SET canonicalCandidateId = NULL WHERE id = ?",
        arguments: [candidateId])
    }
  }

  /// Marks the proposal dismissed while retaining its fingerprint, quote, and title in the
  /// room's prior-candidate history so neither exact repeats nor reworded semantic repeats resurface.
  func dismiss(candidateId: String) throws {
    try dismissCandidates(ids: [candidateId])
  }

  /// Dismisses all selected pending candidate IDs in one transaction (idempotent on already-dismissed IDs).
  func dismissCandidates(ids: [String]) throws {
    guard !ids.isEmpty else { return }
    try dbQueue.write { db in
      for id in Set(ids) {
        try db.execute(
          sql: """
            UPDATE candidate
            SET state = ?, canonicalCandidateId = NULL
            WHERE id = ? AND state = ?
            """,
          arguments: [CoachCandidateState.dismissed.rawValue, id, CoachCandidateState.pending.rawValue])
        try db.execute(
          sql: "UPDATE candidate SET canonicalCandidateId = NULL WHERE canonicalCandidateId = ? AND state = ?",
          arguments: [id, CoachCandidateState.pending.rawValue])
      }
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
    try dbQueue.write { db in
      _ = try task.inserted(db, onConflict: .ignore)
      if let label = task.sourceLabel {
        let candidateId = try String.fetchOne(
          db,
          sql: "SELECT id FROM candidate WHERE taskId = ? ORDER BY createdAt LIMIT 1",
          arguments: [task.id])
        let sourceId = candidateId.map { "cand:\($0)" } ?? "task:\(task.id)"
        let source = CoachTaskSource(
          id: sourceId, taskId: task.id, candidateId: candidateId, sourceKind: task.sourceKind ?? .chat,
          meetingId: task.meetingId, evidenceId: task.evidenceId, sourceLabel: label, sourceQuote: task.sourceQuote,
          sourceCapturedAt: task.sourceCapturedAt ?? task.createdAt, sourceRemoved: task.sourceRemoved)
        _ = try source.inserted(db, onConflict: .ignore)
      }
    }
  }

  func taskSources(taskId: String) throws -> [CoachTaskSource] {
    try dbQueue.read { db in
      try CoachTaskSource.filter(Column("taskId") == taskId).order(Column("sourceCapturedAt").asc).fetchAll(db)
    }
  }

  func allTaskSources() throws -> [String: [CoachTaskSource]] {
    try dbQueue.read { db in
      let all = try CoachTaskSource.order(Column("sourceCapturedAt").asc).fetchAll(db)
      return Dictionary(grouping: all, by: \.taskId)
    }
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

  func evidence(id: String, meetingId: String? = nil) throws -> CoachEvidenceHit? {
    try dbQueue.read { db in
      if let meetingId, !meetingId.isEmpty {
        guard
          let row = try Row.fetchOne(
            db,
            sql: """
              SELECT segment.id, segment.meetingId, segment.text, segment.committedAt, meeting.title
              FROM segment JOIN meeting ON meeting.id = segment.meetingId
              WHERE segment.id = ? AND segment.meetingId = ?
              """,
            arguments: [id, meetingId])
        else {
          return nil
        }
        return CoachEvidenceHit(
          id: row[0], kind: .meeting, meetingId: row[1], label: row[4], text: row[2], at: row[3])
      }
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
    try dbQueue.write { db in
      var seen = Set<CoachCitationReference>()
      var stored: [String] = []
      for raw in citations {
        let parsed = CoachCitationReference(rawValue: raw)
        let resolved: CoachCitationReference
        if parsed.meetingId == nil,
          let meetingId = try String.fetchOne(
            db, sql: "SELECT meetingId FROM segment WHERE id = ?", arguments: [parsed.turnId])
        {
          resolved = CoachCitationReference(meetingId: meetingId, turnId: parsed.turnId)
        } else {
          resolved = parsed
        }
        if seen.insert(resolved).inserted {
          stored.append(resolved.rawValue)
        }
      }
      let message = CoachChatMessage(
        id: UUID().uuidString, role: role, text: text, citations: stored.joined(separator: "\n"), createdAt: now)
      return try message.inserted(db)
    }
  }

  func clearChat() throws {
    _ = try dbQueue.write { db in try CoachChatMessage.deleteAll(db) }
  }

  // MARK: - Recaps

  func recap(meetingId: String) throws -> CoachRecap? {
    try dbQueue.read { db in
      try CoachRecap.filter(Column("meetingId") == meetingId).fetchOne(db)
    }
  }

  func recaps() throws -> [CoachRecap] {
    try dbQueue.read { db in
      try CoachRecap.order(Column("createdAt").desc).fetchAll(db)
    }
  }

  @discardableResult
  func saveRecap(_ recap: CoachRecap, isCurrent: () -> Bool = { true }) throws -> CoachRecap? {
    try saveRecap(
      id: recap.id,
      meetingId: recap.meetingId,
      summary: recap.summary,
      citations: recap.citationIDs,
      decisions: recap.decisionItems,
      openQuestions: recap.openQuestionItems,
      now: recap.createdAt,
      isCurrent: isCurrent
    )
  }

  /// Persists the single recap for a meeting, replacing any prior recap in the same transaction.
  @discardableResult
  func saveRecap(
    id: String = UUID().uuidString,
    meetingId: String,
    summary: String,
    citations: [String],
    decisions: [CoachRecapItem],
    openQuestions: [CoachRecapItem],
    now: Date = Date(),
    isCurrent: () -> Bool = { true }
  ) throws -> CoachRecap? {
    let cleanSummary = summary.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !cleanSummary.isEmpty,
      !citations.isEmpty,
      decisions.allSatisfy({ !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !$0.citations.isEmpty }
      ),
      openQuestions.allSatisfy({
        !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !$0.citations.isEmpty
      })
    else {
      throw CoachStoreError.notFound
    }
    return try dbQueue.write { db in
      guard isCurrent() else { return nil }
      guard try CoachMeeting.fetchOne(db, key: meetingId) != nil else {
        throw CoachStoreError.notFound
      }
      let speechIds = Set(
        try String.fetchAll(
          db,
          sql: "SELECT id FROM segment WHERE meetingId = ? AND kind = ?",
          arguments: [meetingId, CoachSegmentKind.speech.rawValue]
        )
      )
      let allCited = citations + decisions.flatMap(\.citations) + openQuestions.flatMap(\.citations)
      guard allCited.allSatisfy({ speechIds.contains($0) }) else {
        throw CoachStoreError.notFound
      }
      try db.execute(sql: "DELETE FROM recap WHERE meetingId = ?", arguments: [meetingId])
      let recap = CoachRecap(
        id: id,
        meetingId: meetingId,
        summary: cleanSummary,
        citations: citations,
        decisions: decisions,
        openQuestions: openQuestions,
        createdAt: now
      )
      return try recap.inserted(db)
    }
  }

  // MARK: - Persona

  func persona() throws -> CoachPersona {
    try dbQueue.read { db in
      try CoachPersona.fetchOne(db, key: CoachPersona.singletonId) ?? CoachPersona()
    }
  }

  @discardableResult
  func savePersona(_ persona: CoachPersona, now: Date = Date()) throws -> CoachPersona {
    for field in CoachPersonaField.allCases {
      if persona[field].count > CoachPersona.maxFieldCharacters {
        throw CoachStoreError.invalidPersonaField(field)
      }
    }
    var saved = persona
    saved.id = CoachPersona.singletonId
    saved.updatedAt = now
    try dbQueue.write { db in
      try saved.save(db)
    }
    return saved
  }

  func proposals(state: CoachPersonaProposalState? = nil) throws -> [CoachPersonaProposal] {
    try dbQueue.read { db in
      var request = CoachPersonaProposal.order(Column("createdAt").asc, Column("id").asc)
      if let state {
        request = request.filter(Column("state") == state.rawValue)
      }
      return try request.fetchAll(db)
    }
  }

  @discardableResult
  func savePersonaProposals(
    _ proposals: [CoachPersonaProposal],
    meetingId: String,
    isCurrent: () -> Bool = { true }
  ) throws -> [CoachPersonaProposal] {
    guard !proposals.isEmpty else { return [] }
    return try dbQueue.write { db in
      guard isCurrent() else { return [] }
      guard try CoachMeeting.fetchOne(db, key: meetingId) != nil else { return [] }
      var saved: [CoachPersonaProposal] = []
      var seenFields = Set<CoachPersonaField>()
      for proposal in proposals {
        guard proposal.meetingId == meetingId,
          !seenFields.contains(proposal.field)
        else {
          continue
        }
        let proposedText = proposal.proposedText.trimmingCharacters(in: .whitespacesAndNewlines)
        let quote = proposal.quote.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !proposedText.isEmpty,
          proposedText.count <= CoachPersona.maxFieldCharacters,
          !quote.isEmpty,
          let segment = try CoachSegment.fetchOne(db, key: proposal.turnId),
          segment.meetingId == meetingId,
          segment.kind == .speech,
          segment.text.contains(quote)
        else {
          continue
        }
        seenFields.insert(proposal.field)
        try db.execute(
          sql: "DELETE FROM persona_proposal WHERE meetingId = ? AND field = ? AND state = ?",
          arguments: [meetingId, proposal.field.rawValue, CoachPersonaProposalState.pending.rawValue]
        )
        var record = proposal
        record.proposedText = proposedText
        record.quote = quote
        record.state = .pending
        saved.append(try record.inserted(db))
      }
      return saved
    }
  }

  @discardableResult
  func updateProposal(
    id: String,
    state newState: CoachPersonaProposalState,
    now: Date = Date()
  ) throws -> CoachPersonaApprovalResult {
    try dbQueue.write { db in
      guard var proposal = try CoachPersonaProposal.fetchOne(db, key: id) else {
        return .missing
      }
      if proposal.state == .sourceRemoved {
        return .sourceRemoved(proposal)
      }
      switch newState {
      case .dismissed:
        if proposal.state == .dismissed {
          return .noOp(proposal)
        }
        guard proposal.state == .pending else {
          return .noOp(proposal)
        }
        proposal.state = .dismissed
        try proposal.update(db)
        return .dismissed(proposal)
      case .approved:
        if proposal.state == .approved {
          return .noOp(proposal)
        }
        guard proposal.state == .pending else {
          return .noOp(proposal)
        }
        let speechStillExists =
          try Int.fetchOne(
            db,
            sql: "SELECT COUNT(*) FROM segment WHERE id = ? AND meetingId = ? AND kind = ?",
            arguments: [proposal.turnId, proposal.meetingId, CoachSegmentKind.speech.rawValue]
          ) ?? 0
        guard speechStillExists > 0 else {
          proposal.state = .sourceRemoved
          proposal.baseValue = ""
          proposal.proposedText = ""
          proposal.quote = ""
          try proposal.update(db)
          return .sourceRemoved(proposal)
        }
        guard proposal.proposedText.count <= CoachPersona.maxFieldCharacters else {
          throw CoachStoreError.invalidPersonaField(proposal.field)
        }
        var currentPersona = try CoachPersona.fetchOne(db, key: CoachPersona.singletonId) ?? CoachPersona()
        let currentValue = currentPersona[proposal.field]
        guard currentValue == proposal.baseValue else {
          return .conflict(currentValue: currentValue, proposal: proposal)
        }
        currentPersona.id = CoachPersona.singletonId
        currentPersona[proposal.field] = proposal.proposedText
        currentPersona.updatedAt = now
        try currentPersona.save(db)
        proposal.state = .approved
        try proposal.update(db)
        return .approved(currentPersona, proposal)
      case .pending, .sourceRemoved:
        return .noOp(proposal)
      }
    }
  }
  // MARK: - Deletion

  /// Removes the session's text, its proposals and their quotes. Accepted tasks stay as
  /// user-owned records marked Source Removed.
  func deleteMeeting(id: String) throws {
    try dbQueue.write { db in
      try db.execute(
        sql: "UPDATE task SET sourceRemoved = 1, sourceQuote = NULL, evidenceId = NULL WHERE meetingId = ?",
        arguments: [id])
      try db.execute(
        sql: "UPDATE task_source SET sourceRemoved = 1, sourceQuote = NULL, evidenceId = NULL WHERE meetingId = ?",
        arguments: [id])
      try db.execute(
        sql: """
          UPDATE persona_proposal
          SET state = ?, baseValue = '', proposedText = '', quote = ''
          WHERE meetingId = ?
          """,
        arguments: [CoachPersonaProposalState.sourceRemoved.rawValue, id])
      try db.execute(sql: "DELETE FROM recap WHERE meetingId = ?", arguments: [id])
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
