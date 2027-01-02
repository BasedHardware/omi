import Foundation
@preconcurrency import GRDB

/// Sendable wrapper for `[String: Any]` metadata so it can cross the
/// @Sendable database write closure boundary.
private struct ActionItemMetadataPayload: @unchecked Sendable {
  let value: [String: Any]
  init(_ value: [String: Any]) { self.value = value }
}

/// Identity of a task id surfaced to the UI: either a backend id, or
/// "local_<rowid>" minted by `ActionItemRecord.toTaskActionItem()` for a row
/// that has not synced to the backend yet (offline creation, failed create
/// POST). Every storage or API path that receives a surfaced id must resolve
/// both forms — filtering only on the `backendId` column silently no-ops (or
/// throws `recordNotFound`) for unsynced rows.
enum ActionItemTaskIdentity: Equatable {
  case backend(String)
  case localRow(Int64)

  init(surfacedId: String) {
    if surfacedId.hasPrefix("local_"), let rowId = Int64(surfacedId.dropFirst(6)) {
      self = .localRow(rowId)
    } else {
      self = .backend(surfacedId)
    }
  }

  /// True when the task exists only in the local database — there is no
  /// backend row addressable by this id, so backend mutation calls with it
  /// can only 404.
  var isLocalOnly: Bool {
    if case .localRow = self { return true }
    return false
  }
}

/// Actor-based storage manager for action items/tasks with bidirectional sync
/// Provides local-first caching for fast startup and background sync with backend
actor ActionItemStorage {
  static let shared = ActionItemStorage()
  private let repository = RewindRepository(owner: "ActionItemStorage")

  /// Resolve a surfaced task id (backend id or "local_<rowid>") to its record.
  static func fetchRecord(_ database: Database, surfacedId: String) throws -> ActionItemRecord? {
    switch ActionItemTaskIdentity(surfacedId: surfacedId) {
    case .localRow(let rowId):
      return try ActionItemRecord.fetchOne(database, key: rowId)
    case .backend(let id):
      return
        try ActionItemRecord
        .filter(Column("backendId") == id)
        .fetchOne(database)
    }
  }

  private init() {}

  /// Invalidate cached DB queue (called on user switch / sign-out)
  func invalidateCache() async {
    await repository.invalidate()
  }

  /// Ensure database is initialized before use
  func ensureInitialized() async throws -> DatabasePool {
    guard let databasePool = try await repository.databasePool() else {
      throw ActionItemStorageError.databaseNotInitialized
    }
    return databasePool
  }

  // MARK: - Local-First Read Operations

  /// Get action items from local cache for instant display
  /// Returns TaskActionItem for full UI compatibility
  /// Supports filtering by category, source, and priority for efficient SQLite queries
  func getLocalActionItems(
    limit: Int = 50,
    offset: Int = 0,
    completed: Bool? = nil,
    includeDeleted: Bool = false,
    startDate: Date? = nil,
    category: String? = nil,
    source: String? = nil,
    priority: String? = nil
  ) async throws -> [TaskActionItem] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var query = ActionItemRecord.all()
      // Show ALL local items (synced or not) for local-first experience

      if !includeDeleted {
        query = query.filter(Column("deleted") == false)
      }

      if let completed = completed {
        query = query.filter(Column("completed") == completed)
      }

      // Filter by start date (for 7-day filter)
      if let startDate = startDate {
        query = query.filter(Column("createdAt") >= startDate)
      }

      // Filter by category (check both tagsJson and legacy category column)
      if let category = category {
        query = query.filter(
          Column("tagsJson").like("%\"\(category)\"%") || Column("category") == category
        )
      }

      // Filter by source
      if let source = source {
        query = query.filter(Column("source") == source)
      }

      // Filter by priority
      if let priority = priority {
        query = query.filter(Column("priority") == priority)
      }

      // Sort by sortOrder first (drag-and-drop), then due_at, created_at
      let records =
        try query
        .order(Column("sortOrder").ascNullsLast, Column("dueAt").ascNullsLast, Column("createdAt").desc)
        .limit(limit, offset: offset)
        .fetchAll(database)

      return records.map { $0.toTaskActionItem() }
    }
  }

  /// Get every non-deleted action item from the local cache. Reorder persistence
  /// must use this complete set rather than a rendered page, search result, or
  /// filtered subset so hidden rows keep their unique position in a category.
  func getAllLocalActionItems(includeDeleted: Bool = false) async throws -> [TaskActionItem] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var query = ActionItemRecord.all()
      if !includeDeleted {
        query = query.filter(Column("deleted") == false)
      }

      let records =
        try query
        .order(Column("sortOrder").ascNullsLast, Column("dueAt").ascNullsLast, Column("createdAt").desc)
        .fetchAll(database)
      return records.map { $0.toTaskActionItem() }
    }
  }

  /// Check if a non-deleted action item with the given description exists
  func actionItemExists(description: String) async -> Bool {
    guard let db = try? await ensureInitialized() else { return false }
    return
      (try? await db.read { database in
        try ActionItemRecord
          .filter(Column("description") == description)
          .filter(Column("deleted") == false)
          .fetchCount(database) > 0
      }) ?? false
  }

  /// Get a single action item by its surfaced id (backend id or "local_<rowid>")
  func getLocalActionItem(byBackendId backendId: String) async throws -> TaskActionItem? {
    let db = try await ensureInitialized()

    return try await db.read { database in
      guard let record = try Self.fetchRecord(database, surfacedId: backendId) else {
        return nil
      }
      return record.toTaskActionItem()
    }
  }

  /// Get count of local action items
  func getLocalActionItemsCount(
    completed: Bool? = nil,
    includeDeleted: Bool = false,
    startDate: Date? = nil
  ) async throws -> Int {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var query = ActionItemRecord.all()
      // Count ALL local items (synced or not) for local-first experience

      if !includeDeleted {
        query = query.filter(Column("deleted") == false)
      }

      if let completed = completed {
        query = query.filter(Column("completed") == completed)
      }

      if let startDate = startDate {
        query = query.filter(Column("createdAt") >= startDate)
      }

      return try query.fetchCount(database)
    }
  }

  /// Get action items with multiple filter values (OR within groups, AND between groups)
  /// Used when user selects multiple filters in the UI
  func getFilteredActionItems(
    limit: Int = 200,
    offset: Int = 0,
    completedStates: [Bool]? = nil,  // e.g., [true, false] for both done and todo
    includeDeleted: Bool = false,
    categories: [String]? = nil,  // OR logic: matches any category
    sources: [String]? = nil,  // OR logic: matches any source
    priorities: [String]? = nil,  // OR logic: matches any priority
    originCategories: [String]? = nil,  // OR logic: matches any source_category in metadata
    dateAfter: Date? = nil,  // last7Days: dueAt >= date OR (dueAt IS NULL AND createdAt >= date)
    dueDateAfter: Date? = nil,  // dueAt >= date
    dueDateBefore: Date? = nil,  // dueAt < date
    dueDateIsNull: Bool? = nil,  // true = only tasks without dueAt
    createdAfter: Date? = nil  // createdAt >= date (independent of dueAt, unlike dateAfter)
  ) async throws -> [TaskActionItem] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var query = ActionItemRecord.all()

      if !includeDeleted {
        query = query.filter(Column("deleted") == false)
      }

      // Filter by completed states (OR logic)
      if let states = completedStates, !states.isEmpty {
        if states.count == 1 {
          query = query.filter(Column("completed") == states[0])
        }
        // If both true and false, no filter needed (show all)
      }

      // Filter by date (last7Days logic: dueAt >= date OR (dueAt IS NULL AND createdAt >= date))
      if let dateAfter = dateAfter {
        query = query.filter(
          Column("dueAt") >= dateAfter || (Column("dueAt") == nil && Column("createdAt") >= dateAfter)
        )
      }

      // Filter by due date range (for dashboard overdue/today queries)
      if let dueDateAfter = dueDateAfter {
        query = query.filter(Column("dueAt") >= dueDateAfter)
      }
      if let dueDateBefore = dueDateBefore {
        query = query.filter(Column("dueAt") < dueDateBefore)
      }
      if let dueDateIsNull = dueDateIsNull {
        query =
          dueDateIsNull
          ? query.filter(Column("dueAt") == nil)
          : query.filter(Column("dueAt") != nil)
      }
      if let createdAfter = createdAfter {
        query = query.filter(Column("createdAt") >= createdAfter)
      }

      // Filter by categories (OR logic, checking tagsJson and legacy category)
      if let categories = categories, !categories.isEmpty {
        let tagConditions = categories.map { cat in
          Column("tagsJson").like("%\"\(cat)\"%") || Column("category") == cat
        }
        if let combined = tagConditions.first {
          let merged = tagConditions.dropFirst().reduce(combined) { result, next in result || next }
          query = query.filter(merged)
        }
      }

      // Filter by sources (OR logic)
      if let sources = sources, !sources.isEmpty {
        query = query.filter(sources.contains(Column("source")))
      }

      // Filter by priorities (OR logic)
      if let priorities = priorities, !priorities.isEmpty {
        query = query.filter(priorities.contains(Column("priority")))
      }

      // Filter by origin categories (OR logic, checking metadataJson for source_category)
      if let originCategories = originCategories, !originCategories.isEmpty {
        let originConditions = originCategories.map { cat in
          Column("metadataJson").like("%\"source_category\":\"\(cat)\"%")
        }
        if let combined = originConditions.first {
          let merged = originConditions.dropFirst().reduce(combined) { result, next in result || next }
          query = query.filter(merged)
        }
      }

      // Sort by sortOrder first (drag-and-drop), then due_at, created_at
      let records =
        try query
        .order(Column("sortOrder").ascNullsLast, Column("dueAt").ascNullsLast, Column("createdAt").desc)
        .limit(limit, offset: offset)
        .fetchAll(database)

      return records.map { $0.toTaskActionItem() }
    }
  }

  /// Read the bounded incomplete-task surface used by the Tasks page.
  ///
  /// Dated rows are complete because Today/Tomorrow/Later are not pageable.
  /// No Deadline rows are independently paged so this method never loads the
  /// entire undated local universe merely to render the first page.
  func getIncompleteTaskSurface(
    noDeadlineLimit: Int = 100,
    noDeadlineOffset: Int = 0
  ) async throws -> (dated: [TaskActionItem], noDeadline: [TaskActionItem], hasMoreNoDeadline: Bool) {
    let db = try await ensureInitialized()

    return try await db.read { database in
      func filteredIncomplete(
        dueDateIsNull: Bool,
        limit: Int,
        offset: Int
      ) throws -> [TaskActionItem] {
        var query = ActionItemRecord.all()
          .filter(Column("deleted") == false)
          .filter(Column("completed") == false)
        query =
          dueDateIsNull
          ? query.filter(Column("dueAt") == nil)
          : query.filter(Column("dueAt") != nil)
        let records =
          try query
          .order(Column("sortOrder").ascNullsLast, Column("dueAt").ascNullsLast, Column("createdAt").desc)
          .limit(limit, offset: offset)
          .fetchAll(database)
        return records.map { $0.toTaskActionItem() }
      }

      let dated = try filteredIncomplete(dueDateIsNull: false, limit: Int.max, offset: 0)
      let noDeadlineLookahead = try filteredIncomplete(
        dueDateIsNull: true,
        limit: noDeadlineLimit + 1,
        offset: noDeadlineOffset
      )
      return (
        dated: dated,
        noDeadline: Array(noDeadlineLookahead.prefix(noDeadlineLimit)),
        hasMoreNoDeadline: noDeadlineLookahead.count > noDeadlineLimit
      )
    }
  }

  /// Search action items by description text (case-insensitive)
  /// Queries SQLite directly for efficient full-database search
  func searchLocalActionItems(
    query searchText: String,
    limit: Int = 100,
    offset: Int = 0,
    completed: Bool? = nil,
    includeDeleted: Bool = false,
    category: String? = nil,
    source: String? = nil,
    priority: String? = nil
  ) async throws -> [TaskActionItem] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var query = ActionItemRecord.all()

      if !includeDeleted {
        query = query.filter(Column("deleted") == false)
      }

      // Search in description (case-insensitive)
      if !searchText.isEmpty {
        query = query.filter(Column("description").like("%\(searchText)%"))
      }

      if let completed = completed {
        query = query.filter(Column("completed") == completed)
      }

      if let category = category {
        query = query.filter(
          Column("tagsJson").like("%\"\(category)\"%") || Column("category") == category
        )
      }

      if let source = source {
        query = query.filter(Column("source") == source)
      }

      if let priority = priority {
        query = query.filter(Column("priority") == priority)
      }

      // Sort by sortOrder first (drag-and-drop), then due_at, created_at
      let records =
        try query
        .order(Column("sortOrder").ascNullsLast, Column("dueAt").ascNullsLast, Column("createdAt").desc)
        .limit(limit, offset: offset)
        .fetchAll(database)

      return records.map { $0.toTaskActionItem() }
    }
  }

  /// Get count of action items matching search and filters
  func searchLocalActionItemsCount(
    query searchText: String,
    completed: Bool? = nil,
    includeDeleted: Bool = false,
    category: String? = nil,
    source: String? = nil,
    priority: String? = nil
  ) async throws -> Int {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var query = ActionItemRecord.all()

      if !includeDeleted {
        query = query.filter(Column("deleted") == false)
      }

      if !searchText.isEmpty {
        query = query.filter(Column("description").like("%\(searchText)%"))
      }

      if let completed = completed {
        query = query.filter(Column("completed") == completed)
      }

      if let category = category {
        query = query.filter(
          Column("tagsJson").like("%\"\(category)\"%") || Column("category") == category
        )
      }

      if let source = source {
        query = query.filter(Column("source") == source)
      }

      if let priority = priority {
        query = query.filter(Column("priority") == priority)
      }

      return try query.fetchCount(database)
    }
  }

  /// Get count of action items by filter criteria (for filter tag counts)
  func getFilterCounts() async throws -> (
    todo: Int,
    done: Int,
    deleted: Int,
    deletedByAI: Int,
    deletedByUser: Int,
    categories: [String: Int],
    sources: [String: Int],
    priorities: [String: Int],
    origins: [String: Int]
  ) {
    let db = try await ensureInitialized()

    return try await db.read { database in
      let todo =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("completed") == false)
        .fetchCount(database)

      let done =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("completed") == true)
        .fetchCount(database)

      let deleted =
        try ActionItemRecord
        .filter(Column("deleted") == true)
        .fetchCount(database)

      let deletedByAI =
        try Int.fetchOne(
          database,
          sql: """
                SELECT COUNT(*) FROM action_items
                WHERE deleted = 1 AND (deletedBy IS NULL OR deletedBy != 'user')
            """) ?? 0

      let deletedByUser =
        try ActionItemRecord
        .filter(Column("deleted") == true)
        .filter(Column("deletedBy") == "user")
        .fetchCount(database)

      // Category/tag counts - count each known tag using LIKE on tagsJson
      // Only count incomplete tasks so numbers match the default (todo) view
      var categories: [String: Int] = [:]
      let knownTags = [
        "personal", "work", "feature", "bug", "code", "research", "communication", "finance", "health", "other",
      ]
      for tag in knownTags {
        let count =
          try Int.fetchOne(
            database,
            sql: """
                  SELECT COUNT(*) FROM action_items
                  WHERE deleted = 0 AND completed = 0 AND (tagsJson LIKE ? OR (tagsJson IS NULL AND category = ?))
              """, arguments: ["%\"\(tag)\"%", tag]) ?? 0
        if count > 0 {
          categories[tag] = count
        }
      }

      // Source counts (incomplete only to match default view)
      var sources: [String: Int] = [:]
      let sourceRows = try Row.fetchAll(
        database,
        sql: """
              SELECT source, COUNT(*) as count FROM action_items
              WHERE deleted = 0 AND completed = 0 AND source IS NOT NULL
              GROUP BY source
          """)
      for row in sourceRows {
        if let src: String = row["source"], let count: Int = row["count"] {
          sources[src] = count
        }
      }

      // Priority counts (incomplete only to match default view)
      var priorities: [String: Int] = [:]
      let priorityRows = try Row.fetchAll(
        database,
        sql: """
              SELECT priority, COUNT(*) as count FROM action_items
              WHERE deleted = 0 AND completed = 0 AND priority IS NOT NULL
              GROUP BY priority
          """)
      for row in priorityRows {
        if let pri: String = row["priority"], let count: Int = row["count"] {
          priorities[pri] = count
        }
      }

      // Origin (source_category) counts from metadataJson
      var origins: [String: Int] = [:]
      let knownOrigins = [
        "direct_request", "self_generated", "calendar_driven", "reactive", "external_system", "other",
      ]
      for origin in knownOrigins {
        let count =
          try Int.fetchOne(
            database,
            sql: """
                  SELECT COUNT(*) FROM action_items
                  WHERE deleted = 0 AND completed = 0 AND metadataJson LIKE ?
              """, arguments: ["%\"source_category\":\"\(origin)\"%"]) ?? 0
        if count > 0 {
          origins[origin] = count
        }
      }

      return (todo, done, deleted, deletedByAI, deletedByUser, categories, sources, priorities, origins)
    }
  }

  /// Get an action item by local ID
  func getActionItem(id: Int64) async throws -> ActionItemRecord? {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try ActionItemRecord.fetchOne(database, key: id)
    }
  }

  /// Get an action item by the ID the task lists show, backend or local
  func getActionItem(surfacedId: String) async throws -> ActionItemRecord? {
    let db = try await ensureInitialized()
    return try await db.read { try Self.fetchRecord($0, surfacedId: surfacedId) }
  }

  /// Get an action item by backend ID
  func getActionItemByBackendId(_ backendId: String) async throws -> ActionItemRecord? {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try ActionItemRecord
        .filter(Column("backendId") == backendId)
        .fetchOne(database)
    }
  }

  /// Sync multiple TaskActionItems to local storage (batch upsert with full data)
  /// - Parameter overrideStagedDeletions: When true, API data overrides local "staged" deletions
  ///   (used during full sync where we have the complete dataset). When false (default),
  ///   staged deletions are preserved to avoid un-deleting tasks during partial refreshes.
  func syncTaskActionItems(
    _ items: [TaskActionItem],
    overrideStagedDeletions: Bool = false,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    let (skipped, adopted, visibilityChanged) = try await authorization.withCommitLease {
      try await db.write { database -> (Int, Int, Bool) in
        try authorization.require()
        var skipped = 0
        var adopted = 0
        var visibilityChanged = false
        for item in items {
          if var existingRecord =
            try ActionItemRecord
            .filter(Column("backendId") == item.id)
            .fetchOne(database)
          {
            // Skip if local record is newer than incoming API data AND the
            // local change is very recent (< 60s). This protects in-flight
            // optimistic updates (e.g. toggling a task) from being overwritten
            // by stale auto-refresh data. Beyond 60s, trust the API as source
            // of truth — this prevents failed optimistic updates from persisting
            // forever (e.g. user toggled on desktop but API call failed/app crashed).
            // A tombstone awaiting backend acknowledgement outranks anything the server
            // says: the server still returning this task is precisely the condition the
            // tombstone exists for. The 60s optimistic window below is not enough — the
            // retry that flushes the deletion may run minutes or days later.
            if existingRecord.deleted && !existingRecord.backendSynced {
              skipped += 1
              continue
            }
            let incomingTimestamp = item.updatedAt ?? item.createdAt
            let isLocalStagedGuess = overrideStagedDeletions && existingRecord.deletedBy == "staged"
            let isRecentLocalChange = Date().timeIntervalSince(existingRecord.updatedAt) < 60
            if isRecentLocalChange && existingRecord.updatedAt > incomingTimestamp && !isLocalStagedGuess {
              skipped += 1
              continue
            }
            let wasVisible = !existingRecord.completed && !existingRecord.deleted
            existingRecord.updateFrom(item)
            visibilityChanged =
              visibilityChanged || wasVisible != (!existingRecord.completed && !existingRecord.deleted)
            try existingRecord.update(database)
          } else if var orphan =
            try ActionItemRecord
            .filter(Column("backendSynced") == false)
            .filter(Column("backendId") == nil || Column("backendId") == "")
            .filter(Column("description") == item.description)
            .fetchAll(database)
            .first(where: { $0.canBeServerCopy(item) })
          {
            // Adopt orphaned local record: link it to the backend ID.
            // This heals records where saveTaskToSQLite succeeded but
            // markSynced failed (e.g. app crash between backend sync and local update).
            // Match by description only — backend may not preserve the client's
            // `source` (manual tasks frequently come back with source=nil),
            // and a stricter match here causes the orphan to never be adopted,
            // leaving the manual unsynced and producing a duplicate row on every
            // pull that returns the same task.
            let wasVisible = !orphan.completed && !orphan.deleted
            let finished = orphan.bind(to: item)
            orphan.updateFrom(item)
            visibilityChanged = visibilityChanged || wasVisible != (!orphan.completed && !orphan.deleted)
            try orphan.update(database)
            if finished { try Self.insertNextOccurrence(of: orphan, in: database) }
            adopted += 1
          } else {
            var newRecord = ActionItemRecord.from(item)
            // Auto-assign max+1 score for tasks arriving without a score
            if newRecord.relevanceScore == nil {
              let maxScore =
                try Int.fetchOne(
                  database,
                  sql: """
                        SELECT COALESCE(MAX(relevanceScore), 0) FROM action_items
                        WHERE completed = 0 AND deleted = 0 AND relevanceScore IS NOT NULL
                    """) ?? 0
              newRecord.relevanceScore = maxScore + 1
              newRecord.scoredAt = Date()
            }
            if !newRecord.completed && !newRecord.deleted {
              visibilityChanged = true
            }
            _ = try newRecord.inserted(database)
          }
        }
        try authorization.require()
        return (skipped, adopted, visibilityChanged)
      }
    }

    let message: String
    if skipped > 0 || adopted > 0 {
      message =
        "ActionItemStorage: Synced \(items.count) task action items from backend (skipped \(skipped) newer local, adopted \(adopted) orphans)"
    } else {
      message = "ActionItemStorage: Synced \(items.count) task action items from backend"
    }
    if visibilityChanged {
      HomeKnowledgeCountInvalidation.post(logMessage: message)
    } else {
      log(message)
    }
    SiriIndexHooks.tasksChanged(items.map(\.id))
  }
  /// Reconcile dashboard visibility fields from authoritative server rows without
  /// overwriting user-editable task content. This deliberately bypasses the
  /// 60-second optimistic-update guard in `syncTaskActionItems` only for completion
  /// and deletion; due dates are reconciled only when they are not protected by a
  /// recent local edit, because due date edits are PATCHed optimistically.
  @discardableResult
  func reconcileDashboardVisibilityFields(
    _ items: [TaskActionItem],
    authorization: LocalMutationAuthorization
  ) async throws -> Int {
    try authorization.require()
    guard !items.isEmpty else { return 0 }
    let db = try await ensureInitialized()

    let reconciled = try await authorization.withCommitLease {
      try await db.write { database -> Int in
        try authorization.require()
        var count = 0
        for item in items {
          guard
            var record =
              try ActionItemRecord
              .filter(Column("backendId") == item.id)
              .fetchOne(database)
          else { continue }
          // Same rule as `syncTaskActionItems`: a delete the server has not
          // acknowledged outranks the server still listing the task.
          if record.deleted && !record.backendSynced { continue }

          // The list/detail wire model carries no `deleted` field; the
          // backend projects soft retirement as status cancelled/superseded.
          // `TaskActionItem.isRetired` is the one lifecycle projection for
          // every caller, so a dashboard detail refresh cannot resurrect a
          // task that the canonical list has already retired.
          let incomingDeleted = item.isRetired
          var changed = false

          let (completed, waiting) = (record.completed, record.pendingEditFields)
          record.takeCompletion(from: item)
          if record.completed != completed || record.pendingEditFields != waiting { changed = true }
          if record.deleted != incomingDeleted {
            record.deleted = incomingDeleted
            record.deletedBy = item.deletedBy
            changed = true
          } else if incomingDeleted, record.deletedBy != item.deletedBy {
            record.deletedBy = item.deletedBy
            changed = true
          }
          let incomingTimestamp = item.updatedAt ?? item.createdAt
          let protectsRecentLocalDueDate =
            Date().timeIntervalSince(record.updatedAt) < 60
            && record.updatedAt > incomingTimestamp
          if record.dueAt != item.dueAt && !protectsRecentLocalDueDate && !record.pendingEdits.contains(.dueAt) {
            record.dueAt = item.dueAt
            changed = true
          }

          guard changed else { continue }
          if incomingTimestamp > record.updatedAt {
            record.updatedAt = incomingTimestamp
          }
          try record.update(database)
          count += 1
        }
        try authorization.require()
        return count
      }
    }

    if reconciled > 0 {
      SiriIndexHooks.tasksChanged(items.map(\.id))
      HomeKnowledgeCountInvalidation.post(
        logMessage: "ActionItemStorage: Reconciled \(reconciled) dashboard visibility fields from backend"
      )
    }
    return reconciled
  }

  /// Hard-delete incomplete tasks NOT present in the API response.
  /// This cleans up tasks that were moved to staged_tasks or deleted on the backend
  /// but still linger in local SQLite, preventing phantom entries in the task list.
  func markAbsentTasksAsStaged(
    apiIds: Set<String>,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    // Safety guard: never wipe all tasks if the API set is empty (backend error)
    guard !apiIds.isEmpty else {
      log("ActionItemStorage: markAbsentTasksAsStaged skipped — empty API set")
      return
    }
    let db = try await ensureInitialized()
    let deletedIds = try await authorization.withCommitLease {
      try await db.write { database -> [String] in
        try authorization.require()
        let records =
          try ActionItemRecord
          .filter(Column("completed") == false)
          .filter(Column("deleted") == false)
          .filter(Column("backendId") != nil)
          // Reopened or edited here and not sent yet: the server's list can't know it.
          .filter(Column("pendingEditFields") == nil)
          .fetchAll(database)

        var deletedIds: [String] = []
        for record in records {
          guard let backendId = record.backendId, !backendId.isEmpty else { continue }
          if !apiIds.contains(backendId) {
            try record.delete(database)
            deletedIds.append(backendId)
          }
        }
        try authorization.require()
        return deletedIds
      }
    }

    if !deletedIds.isEmpty {
      await SiriIndexHooks.tasksDeleted(deletedIds)
      HomeKnowledgeCountInvalidation.post(
        logMessage: "ActionItemStorage: Hard-deleted \(deletedIds.count) absent tasks during full sync"
      )
    }
  }

  /// Hard-delete local tasks whose backendId is NOT in the given API set.
  /// Only targets synced records (backendSynced=true, backendId present) to avoid
  /// deleting locally-created tasks that haven't been pushed yet.
  /// Returns the number of records deleted.
  func hardDeleteAbsentTasks(
    apiIds: Set<String>,
    authorization: LocalMutationAuthorization,
    confirmedEmpty: Bool = false
  ) async throws -> Int {
    try authorization.require()
    // An empty API set is trusted only when the caller independently confirmed
    // the account has zero incomplete tasks (TasksStore verifies through the
    // IDs endpoint first); an unconfirmed empty set is treated as a backend
    // error so a bogus empty page can never wipe local rows.
    guard !apiIds.isEmpty || confirmedEmpty else {
      log("ActionItemStorage: hardDeleteAbsentTasks skipped — empty API set")
      return 0
    }

    let db = try await ensureInitialized()
    let deletedIds = try await authorization.withCommitLease {
      try await db.write { database -> [String] in
        try authorization.require()
        let records =
          try ActionItemRecord
          .filter(Column("completed") == false)
          .filter(Column("deleted") == false)
          .filter(Column("backendId") != nil)
          // Reopened or edited here and not sent yet: the server's list can't know it.
          .filter(Column("pendingEditFields") == nil)
          .filter(Column("backendSynced") == true)
          .fetchAll(database)

        var deletedIds: [String] = []
        for record in records {
          guard let backendId = record.backendId, !backendId.isEmpty else { continue }
          if !apiIds.contains(backendId) {
            try database.execute(
              sql: "DELETE FROM action_items WHERE id = ?",
              arguments: [record.id]
            )
            deletedIds.append(backendId)
          }
        }
        try authorization.require()
        return deletedIds
      }
    }

    if !deletedIds.isEmpty {
      await SiriIndexHooks.tasksDeleted(deletedIds)
      HomeKnowledgeCountInvalidation.post(
        logMessage: "ActionItemStorage: hard-deleted \(deletedIds.count) absent tasks")
    }

    return deletedIds.count
  }

  /// Permanently delete an action item from local cache by backend ID.
  /// Used when user explicitly deletes a task.
  func hardDeleteByBackendId(
    _ backendId: String,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()
    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        try database.execute(
          sql: "DELETE FROM action_items WHERE backendId = ?",
          arguments: [backendId]
        )
        try authorization.require()
      }
    }

    HomeKnowledgeCountInvalidation.post(
      logMessage: "ActionItemStorage: Hard deleted action item with backendId \(backendId)")
    await SiriIndexHooks.taskDeleted(backendId)
  }

  // MARK: - Local Extraction Operations

  /// Insert a locally extracted action item (before backend sync)
  @discardableResult
  func insertLocalActionItem(
    _ record: ActionItemRecord,
    authorization: LocalMutationAuthorization
  ) async throws -> ActionItemRecord {
    try authorization.require()
    let db = try await ensureInitialized()

    var insertRecord = record
    insertRecord.backendSynced = false
    let recordToInsert = insertRecord

    let inserted = try await authorization.withCommitLease {
      try authorization.require()
      do {
        return try await db.write { database in
          try authorization.require()
          let inserted = try recordToInsert.inserted(database)
          try authorization.require()
          return inserted
        }
      } catch {
        guard RewindFTSDefinition.actionItems.matchesRepairableError(error) else {
          throw error
        }

        logError("ActionItemStorage: action_items_fts write failed; repairing FTS index and retrying once")
        try authorization.require()
        try await self.repository.repairFTS(
          .actionItems,
          in: db,
          reason: "insertLocalActionItem"
        )
        try authorization.require()
        return try await db.write { database in
          try authorization.require()
          let inserted = try recordToInsert.inserted(database)
          try authorization.require()
          return inserted
        }
      }
    }
    HomeKnowledgeCountInvalidation.post(
      logMessage: "ActionItemStorage: Inserted local action item (id: \(inserted.id ?? -1))")
    return inserted
  }

  /// Insert a screen observation (context captured during task extraction)
  @discardableResult
  func insertObservation(
    _ record: ObservationRecord,
    authorization: LocalMutationAuthorization
  ) async throws -> ObservationRecord {
    try authorization.require()
    let db = try await ensureInitialized()

    let inserted = try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        let inserted = try record.inserted(database)
        try authorization.require()
        return inserted
      }
    }

    log(
      "ActionItemStorage: Inserted observation (id: \(inserted.id ?? -1), app: \(inserted.appName), hasTask: \(inserted.hasTask))"
    )
    return inserted
  }

  /// Bind a local row to the task the server created from it.
  ///
  /// The row may have changed while the create was in flight. An edit stays pending so it can be
  /// sent; a deleted row leaves a tombstone, so the server's copy is deleted too.
  /// - Returns: the bound row, or nil when the task was deleted in the meantime.
  @discardableResult
  func markSynced(
    id: Int64,
    created: TaskActionItem,
    authorization: LocalMutationAuthorization
  ) async throws -> ActionItemRecord? {
    try authorization.require()
    let db = try await ensureInitialized()

    let bound = try await authorization.withCommitLease {
      try await db.write { database -> ActionItemRecord? in
        try authorization.require()
        // A list refresh can have cached the server's copy as a second row before this reply.
        try database.execute(
          sql: "DELETE FROM action_items WHERE backendId = ? AND id != ?", arguments: [created.id, id])
        guard var record = try ActionItemRecord.fetchOne(database, key: id) else {
          var tombstone = ActionItemRecord.from(created)
          tombstone.deleted = true
          tombstone.deletedBy = "user"
          tombstone.backendSynced = false
          _ = try tombstone.inserted(database)
          return nil
        }
        let finished = record.bind(to: created)
        record.backendId = created.id
        record.backendSynced = true
        record.updatedAt = Date()
        try record.update(database)
        if finished { try Self.insertNextOccurrence(of: record, in: database) }
        try authorization.require()
        return record
      }
    }
    log("ActionItemStorage: Bound action item \(id) to backend task \(created.id)")
    SiriIndexHooks.tasksChanged([created.id])
    return bound
  }

  /// Rows with user edits the server has not acknowledged.
  func getPendingEdits() async throws -> [ActionItemRecord] {
    let db = try await ensureInitialized()
    return try await db.read { database in
      try ActionItemRecord
        .filter(Column("pendingEditFields") != nil)
        .filter(Column("deleted") == false)
        .filter(Column("backendId") != nil && Column("backendId") != "")
        .fetchAll(database)
    }
  }

  /// The server answered with `answer` after `row` was sent, or merely asked about.
  ///
  /// Only the `fields` it carried are settled, and only where the value is still the one that was
  /// sent. A settled finish leaves the next occurrence of a repeating task in the same transaction,
  /// so neither a quit nor a second path can lose or double it.
  @discardableResult
  func settle(
    _ row: ActionItemRecord, fields: Set<TaskEditField>, answer: TaskActionItem,
    authorization: LocalMutationAuthorization
  ) async throws -> ActionItemRecord? {
    try authorization.require()
    let db = try await ensureInitialized()
    let settled = try await authorization.withCommitLease {
      try await db.write { database -> ActionItemRecord? in
        try authorization.require()
        guard var record = try ActionItemRecord.fetchOne(database, key: row.id) else { return nil }
        let editedSince = record.updatedAt != row.updatedAt
        let settled = record.pendingEdits.intersection(fields).filter { record.hasSame($0, as: row) }
        record.pendingEdits.subtract(settled)
        // Our own request moved the server's clock on; that is not somebody else's change.
        if !fields.isEmpty { record.keepCompletion(past: answer) }
        if !record.deleted, !editedSince { record.updateFrom(answer) }
        try record.update(database)
        if settled.contains(.completed) { try Self.insertNextOccurrence(of: record, in: database) }
        try authorization.require()
        return record
      }
    }
    HomeKnowledgeCountInvalidation.post(logMessage: "ActionItemStorage: Server settled \(answer.id)")
    SiriIndexHooks.tasksChanged([answer.id])
    return settled
  }

  /// The server will never take `fields` as they were sent.
  func dropPendingEdits(
    _ row: ActionItemRecord, fields: Set<TaskEditField>, authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()
    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        guard var record = try ActionItemRecord.fetchOne(database, key: row.id) else { return }
        record.pendingEdits.subtract(fields.filter { record.hasSame($0, as: row) })
        try record.update(database)
      }
    }
  }

  private static func insertNextOccurrence(of finished: ActionItemRecord, in database: Database) throws {
    guard let next = finished.nextOccurrence(),
      try ActionItemRecord.filter(Column("repeatKey") == next.repeatKey).isEmpty(database)
    else { return }
    _ = try next.inserted(database)
  }

  /// A finished task deleted before its finish was sent never sends it, so its repeat starts now.
  static func settleFinishOfDeleted(_ record: inout ActionItemRecord, in database: Database) throws {
    guard record.pendingEdits.contains(.completed) else { return }
    try insertNextOccurrence(of: record, in: database)
    record.pendingEdits.remove(.completed)
  }

  /// Get action items that haven't been synced to backend yet
  /// - Parameter includeRecent: When true, skips the 30-second age filter (used when syncing
  ///   items created via raw SQL where no API call is in-flight). A next repeat is never in flight.
  func getUnsyncedActionItems(includeRecent: Bool = false) async throws -> [ActionItemRecord] {
    let db = try await ensureInitialized()
    let ageThreshold = Date().addingTimeInterval(-30)

    return try await db.read { database in
      var request =
        ActionItemRecord
        .filter(Column("backendSynced") == false)
        .filter(Column("backendId") == nil || Column("backendId") == "")
        .filter(Column("deleted") == false)
      if !includeRecent {
        request = request.filter(Column("createdAt") < ageThreshold || Column("repeatKey") != nil)
      }
      return
        try request
        .order(Column("createdAt").asc)
        .fetchAll(database)
    }
  }

  // MARK: - Update Operations
  /// Optimistically update completion status locally (before API call)
  func updateCompletionStatus(
    backendId: String,
    completed: Bool,
    keepsPendingUntilSent: Bool = false,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        guard var record = try Self.fetchRecord(database, surfacedId: backendId) else {
          throw ActionItemStorageError.recordNotFound
        }
        if keepsPendingUntilSent || (record.backendId ?? "").isEmpty {
          record.setCompletedHere(completed)
        } else {
          record.completed = completed
          record.pendingEdits.remove(.completed)
        }
        record.updatedAt = Date()
        try record.update(database)
        try authorization.require()
      }
    }

    HomeKnowledgeCountInvalidation.post(
      logMessage: "ActionItemStorage: Locally set completed=\(completed) for \(backendId)")
    SiriIndexHooks.tasksChanged([backendId])
  }
  /// Optimistically update task fields locally (before API call)
  func updateActionItemFields(
    backendId: String,
    description: String? = nil,
    dueAt: Date? = nil,
    clearDueAt: Bool = false,
    priority: String? = nil,
    metadata: [String: Any]? = nil,
    metadataBox: ActionItemMetadataBox? = nil,
    recurrenceRule: String? = nil,
    workstreamId: String? = nil,
    keepsPendingUntilSent: Bool = false,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()
    let metadataPayload = (metadataBox?.value ?? metadata).map { ActionItemMetadataPayload($0) }

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        guard var record = try Self.fetchRecord(database, surfacedId: backendId) else {
          throw ActionItemStorageError.recordNotFound
        }
        if let description = description {
          record.description = description
        }
        if clearDueAt {
          record.dueAt = nil
        } else if let dueAt = dueAt {
          record.dueAt = dueAt
        }
        if let priority = priority {
          record.priority = priority
        }
        if let metadata = metadataPayload?.value {
          record.setMetadata(metadata)
        }
        if let recurrenceRule = recurrenceRule {
          record.recurrenceRule = recurrenceRule.isEmpty ? nil : recurrenceRule
        }
        if let workstreamId {
          record.workstreamId = workstreamId
        }
        // The create sends an unsent task whole; the marks tell what was changed after it left.
        if keepsPendingUntilSent || (record.backendId ?? "").isEmpty {
          if description != nil { record.pendingEdits.insert(.description) }
          if clearDueAt || dueAt != nil { record.pendingEdits.insert(.dueAt) }
          if priority != nil { record.pendingEdits.insert(.priority) }
          if metadataPayload != nil { record.pendingEdits.insert(.metadata) }
          if recurrenceRule != nil { record.pendingEdits.insert(.recurrenceRule) }
        }
        record.updatedAt = Date()
        try record.update(database)
        try authorization.require()
      }
    }

    log("ActionItemStorage: Locally updated fields for \(backendId)")
    SiriIndexHooks.tasksChanged([backendId])
  }

  /// Batch update sort orders and indent levels in SQLite
  func updateSortOrders(
    _ updates: [(backendId: String, sortOrder: Int, indentLevel: Int)],
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        for update in updates {
          switch ActionItemTaskIdentity(surfacedId: update.backendId) {
          case .localRow(let rowId):
            try database.execute(
              sql: "UPDATE action_items SET sortOrder = ?, indentLevel = ?, updatedAt = ? WHERE id = ?",
              arguments: [update.sortOrder, update.indentLevel, Date(), rowId]
            )
          case .backend(let backendId):
            try database.execute(
              sql: "UPDATE action_items SET sortOrder = ?, indentLevel = ?, updatedAt = ? WHERE backendId = ?",
              arguments: [update.sortOrder, update.indentLevel, Date(), backendId]
            )
          }
        }
        try authorization.require()
      }
    }

    log("ActionItemStorage: Updated sort orders for \(updates.count) items")
  }

  /// Purge all soft-deleted items from local SQLite (one-time cleanup during full sync)
  func purgeAllSoftDeletedItems(
    authorization: LocalMutationAuthorization
  ) async throws -> Int {
    try authorization.require()
    let db = try await ensureInitialized()

    let count = try await authorization.withCommitLease {
      try await db.write { database -> Int in
        try authorization.require()
        // Pending tombstones are the durable record of an unacknowledged backend
        // delete; purging them here would re-open the resurrection hole this purge
        // is part of cleaning up.
        let pendingClause = "NOT (backendSynced = 0 AND backendId IS NOT NULL AND backendId != '')"
        let count =
          try Int.fetchOne(
            database, sql: "SELECT COUNT(*) FROM action_items WHERE deleted = 1 AND \(pendingClause)") ?? 0
        if count > 0 {
          try database.execute(sql: "DELETE FROM action_items WHERE deleted = 1 AND \(pendingClause)")
        }
        try authorization.require()
        return count
      }
    }

    if count > 0 {
      log("ActionItemStorage: Purged \(count) soft-deleted items from SQLite")
    }
    return count
  }

  /// Mark a synced task deleted locally while the backend delete is still in flight.
  ///
  /// The previous shape was a local hard delete plus a fire-and-forget backend call: one
  /// network failure and nothing anywhere remembered the deletion, so the next cloud
  /// hydration re-inserted the task. (450 of Nik's deleted tasks came back exactly this
  /// way.) A deletion the server has not acknowledged must leave a tombstone —
  /// `deleted = 1, backendSynced = 0` — that hydration refuses to overwrite and a retry
  /// pass can flush later.
  func markActionItemDeletedPendingBackendSync(
    backendId: String,
    deletedBy: String? = "user",
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        if var record = try Self.fetchRecord(database, surfacedId: backendId) {
          try Self.settleFinishOfDeleted(&record, in: database)
          record.deleted = true
          record.deletedBy = deletedBy
          record.backendSynced = false
          record.updatedAt = Date()
          try record.update(database)
        }
        try authorization.require()
      }
    }

    HomeKnowledgeCountInvalidation.post(
      logMessage: "ActionItemStorage: Tombstoned action item \(backendId) pending backend delete")
    await SiriIndexHooks.taskDeleted(backendId)
  }
  /// The server acknowledged the delete: clear the pending flag but keep the tombstone.
  ///
  /// Hard-deleting the row here (the previous shape) threw away the only record of *who*
  /// retired the task. The backend has no `deleted_by` field, so the row the Removed lane
  /// re-fetches always reports `deletedBy: nil` — every user deletion came back attributed
  /// to the AI, "Removed by me" was structurally empty, and `getRecentDeletedTasks(deletedBy:
  /// "user")` returned nothing, so task extraction kept re-suggesting tasks the user had
  /// explicitly removed. The retirement is already durable server-side; keeping the local
  /// row costs one tombstone and preserves the provenance.
  func markActionItemDeletionAcknowledged(
    backendId: String,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        if var record = try Self.fetchRecord(database, surfacedId: backendId) {
          record.deleted = true
          record.backendSynced = true
          record.updatedAt = Date()
          try record.update(database)
        }
        try authorization.require()
      }
    }

    HomeKnowledgeCountInvalidation.post(
      logMessage: "ActionItemStorage: Backend acknowledged deletion of \(backendId)")
    await SiriIndexHooks.taskDeleted(backendId)
  }
  /// Backend IDs whose deletion the server has not yet acknowledged.
  func getPendingBackendDeletionIds() async throws -> [String] {
    let db = try await ensureInitialized()
    return try await db.read { database in
      try ActionItemRecord
        .filter(Column("deleted") == true)
        .filter(Column("backendSynced") == false)
        .filter(Column("backendId") != nil && Column("backendId") != "")
        .fetchAll(database)
        .compactMap { $0.backendId }
    }
  }

  /// Delete a task surfaced with a local id. Its create may have finished in the meantime; then the
  /// server has it too and the row becomes a tombstone.
  /// - Returns: the backend id still to be deleted, or nil when the server never had the task.
  func deleteLocalOnlyActionItem(
    _ surfacedId: String,
    authorization: LocalMutationAuthorization
  ) async throws -> String? {
    try authorization.require()
    let db = try await ensureInitialized()
    let backendId = try await authorization.withCommitLease {
      try await db.write { database -> String? in
        try authorization.require()
        guard var record = try Self.fetchRecord(database, surfacedId: surfacedId) else { return nil }
        try Self.settleFinishOfDeleted(&record, in: database)
        guard let backendId = record.backendId, !backendId.isEmpty else {
          try record.delete(database)
          return nil
        }
        record.deleted = true
        record.deletedBy = "user"
        record.backendSynced = false
        record.updatedAt = Date()
        try record.update(database)
        return backendId
      }
    }
    HomeKnowledgeCountInvalidation.post(logMessage: "ActionItemStorage: Deleted local action item \(surfacedId)")
    await SiriIndexHooks.taskDeleted(backendId ?? surfacedId)
    return backendId
  }

  /// Hard-delete a row. Only for rows that must leave no trace: a local-only task the
  /// server never saw, and the undo purge before a restore re-inserts the task. A synced
  /// deletion goes through `markActionItemDeletedPendingBackendSync` +
  /// `markActionItemDeletionAcknowledged` instead, so its provenance survives.
  func deleteActionItemByBackendId(
    _ backendId: String,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        if let record = try Self.fetchRecord(database, surfacedId: backendId) {
          try record.delete(database)
        }
        try authorization.require()
      }
    }

    HomeKnowledgeCountInvalidation.post(
      logMessage: "ActionItemStorage: Hard-deleted action item with backendId \(backendId)")
    await SiriIndexHooks.taskDeleted(backendId)
  }
  // MARK: - FTS5 Search & Context Methods

  /// Full-text search on action item descriptions using FTS5 with BM25 ranking
  func searchFTS(
    query: String,
    limit: Int = 20,
    includeCompleted: Bool = true,
    includeDeleted: Bool = false
  ) async throws -> [(
    backendId: String?, description: String, completed: Bool, deleted: Bool, deletedBy: String?, relevanceScore: Int?
  )] {
    let db = try await ensureInitialized()
    // Sanitize FTS5 query: strip special characters that could be misinterpreted
    let sanitizedQuery = query.map { $0.isLetter || $0.isNumber || $0 == "*" || $0 == " " ? $0 : Character(" ") }
      .map(String.init).joined()
      .components(separatedBy: .whitespaces).filter { !$0.isEmpty }.joined(separator: " ")
    guard !sanitizedQuery.isEmpty else { return [] }

    return try await db.read { database in
      var sql = """
        SELECT a.backendId, a.description, a.completed, a.deleted, a.deletedBy, a.relevanceScore
        FROM action_items a
        JOIN action_items_fts fts ON fts.rowid = a.id
        WHERE action_items_fts MATCH ?
        """
      var arguments: [DatabaseValueConvertible] = [sanitizedQuery]

      if !includeCompleted {
        sql += " AND a.completed = 0"
      }
      if !includeDeleted {
        sql += " AND a.deleted = 0"
      }

      sql += " ORDER BY bm25(action_items_fts) ASC LIMIT ?"
      arguments.append(limit)

      return try Row.fetchAll(database, sql: sql, arguments: StatementArguments(arguments)).map { row in
        (
          backendId: row["backendId"] as String?,
          description: row["description"] as String,
          completed: row["completed"] as Bool,
          deleted: row["deleted"] as Bool,
          deletedBy: row["deletedBy"] as String?,
          relevanceScore: row["relevanceScore"] as Int?
        )
      }
    }
  }

  /// Get active tasks with the highest relevance (lowest score = most important)
  func getTopRelevanceTasks(limit: Int = 30) async throws -> [(
    backendId: String?, description: String, priority: String?, relevanceScore: Int?
  )] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try Row.fetchAll(
        database,
        sql: """
              SELECT backendId, description, priority, relevanceScore FROM action_items
              WHERE completed = 0 AND deleted = 0 AND relevanceScore IS NOT NULL
              ORDER BY relevanceScore ASC LIMIT ?
          """, arguments: [limit]
      ).map { row in
        (
          backendId: row["backendId"] as String?,
          description: row["description"] as String,
          priority: row["priority"] as String?,
          relevanceScore: row["relevanceScore"] as Int?
        )
      }
    }
  }

  /// Get most recently created active tasks
  func getRecentActiveTasks(limit: Int = 30) async throws -> [(
    backendId: String?, description: String, priority: String?, relevanceScore: Int?
  )] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try Row.fetchAll(
        database,
        sql: """
              SELECT backendId, description, priority, relevanceScore FROM action_items
              WHERE completed = 0 AND deleted = 0
              ORDER BY createdAt DESC LIMIT ?
          """, arguments: [limit]
      ).map { row in
        (
          backendId: row["backendId"] as String?,
          description: row["description"] as String,
          priority: row["priority"] as String?,
          relevanceScore: row["relevanceScore"] as Int?
        )
      }
    }
  }

  /// One-time backfill: assign max+1 sequentially to all active unscored tasks.
  /// Returns the number of tasks that were backfilled.
  func backfillUnscoredTasks(
    authorization: LocalMutationAuthorization
  ) async throws -> Int {
    try authorization.require()
    let db = try await ensureInitialized()

    return try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        let maxScore =
          try Int.fetchOne(
            database,
            sql: """
                  SELECT COALESCE(MAX(relevanceScore), 0) FROM action_items
                  WHERE completed = 0 AND deleted = 0 AND relevanceScore IS NOT NULL
              """) ?? 0

        let unscoredIds = try Int64.fetchAll(
          database,
          sql: """
                SELECT id FROM action_items
                WHERE completed = 0 AND deleted = 0 AND relevanceScore IS NULL
                ORDER BY createdAt ASC
            """)

        guard !unscoredIds.isEmpty else { return 0 }

        for (index, id) in unscoredIds.enumerated() {
          try database.execute(
            sql: "UPDATE action_items SET relevanceScore = ? WHERE id = ?",
            arguments: [maxScore + 1 + index, id]
          )
        }
        try authorization.require()
        return unscoredIds.count
      }
    }
  }

  /// Get the current relevance score range (min and max) for active tasks
  func getRelevanceScoreRange() async throws -> (min: Int, max: Int) {
    let db = try await ensureInitialized()

    return try await db.read { database in
      let row = try Row.fetchOne(
        database,
        sql: """
              SELECT COALESCE(MIN(relevanceScore), 0) as minScore,
                     COALESCE(MAX(relevanceScore), 0) as maxScore
              FROM action_items
              WHERE completed = 0 AND deleted = 0 AND relevanceScore IS NOT NULL
          """)
      // GRDB decodes INTEGER (incl. MIN/MAX aggregates) as Int64, and
      // `Int64 as? Int` is always nil — a bare `as? Int` would pin both bounds to
      // 0. Match the typed-decode idiom used elsewhere in this file.
      return (
        min: (row?["minScore"] as? Int64).map(Int.init) ?? 0,
        max: (row?["maxScore"] as? Int64).map(Int.init) ?? 0
      )
    }
  }

  /// Compact relevance scores after a task is completed or deleted.
  /// Shifts all scores above the removed score down by 1 to fill the gap.
  func compactScoresAfterRemoval(
    removedScore: Int,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        let now = Date()
        try database.execute(
          sql: """
                UPDATE action_items
                SET relevanceScore = relevanceScore - 1, updatedAt = ?
                WHERE relevanceScore IS NOT NULL AND relevanceScore > ?
                  AND completed = 0 AND deleted = 0
            """, arguments: [now, removedScore])
        try authorization.require()
      }
    }
    log("ActionItemStorage: Compacted scores after removing score \(removedScore)")
  }

  /// Get recent completed tasks
  func getRecentCompletedTasks(limit: Int = 10) async throws -> [(id: Int64, description: String)] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try Row.fetchAll(
        database,
        sql: """
              SELECT id, description FROM action_items
              WHERE completed = 1 AND deleted = 0
              ORDER BY updatedAt DESC LIMIT ?
          """, arguments: [limit]
      ).map { row in
        (
          id: row["id"] as Int64,
          description: row["description"] as String
        )
      }
    }
  }

  /// Get recent user-deleted tasks (deletedBy = "user")
  func getRecentDeletedTasks(limit: Int = 10, deletedBy: String? = "user") async throws -> [(
    id: Int64, description: String
  )] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var sql = "SELECT id, description FROM action_items WHERE deleted = 1"
      var arguments: [DatabaseValueConvertible] = []

      if let deletedBy = deletedBy {
        sql += " AND deletedBy = ?"
        arguments.append(deletedBy)
      }

      sql += " ORDER BY updatedAt DESC LIMIT ?"
      arguments.append(limit)

      return try Row.fetchAll(database, sql: sql, arguments: StatementArguments(arguments)).map { row in
        (
          id: row["id"] as Int64,
          description: row["description"] as String
        )
      }
    }
  }

  /// Get all embeddings for loading into memory index
  func getAllEmbeddings() async throws -> [(id: Int64, embedding: Data)] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try Row.fetchAll(
        database,
        sql: """
              SELECT id, embedding FROM action_items
              WHERE embedding IS NOT NULL
          """
      ).compactMap { row in
        guard let id: Int64 = row["id"],
          let embedding: Data = row["embedding"]
        else { return nil }
        return (id: id, embedding: embedding)
      }
    }
  }

  /// Get action items missing embeddings (for backfill)
  func getItemsMissingEmbeddings(limit: Int = 100) async throws -> [(id: Int64, description: String)] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      try Row.fetchAll(
        database,
        sql: """
              SELECT id, description FROM action_items
              WHERE embedding IS NULL AND deleted = 0
              ORDER BY createdAt DESC LIMIT ?
          """, arguments: [limit]
      ).map { row in
        (
          id: row["id"] as Int64,
          description: row["description"] as String
        )
      }
    }
  }

  /// Store embedding BLOB for a specific action item
  func updateEmbedding(
    id: Int64,
    embedding: Data,
    authorization: LocalMutationAuthorization
  ) async throws {
    try authorization.require()
    let db = try await ensureInitialized()

    try await authorization.withCommitLease {
      try await db.write { database in
        try authorization.require()
        try database.execute(
          sql: "UPDATE action_items SET embedding = ? WHERE id = ?",
          arguments: [embedding, id]
        )
        try authorization.require()
      }
    }
  }

  // MARK: - Relevance Scores

  /// Get ALL incomplete AI tasks regardless of score status (for full rescore)
  func getAllAITasks(limit: Int = 10000) async throws -> [TaskActionItem] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      let records =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("completed") == false)
        .filter(Column("source") != "manual")
        .order(Column("dueAt").ascNullsLast, Column("createdAt").desc)
        .limit(limit)
        .fetchAll(database)

      return records.map { $0.toTaskActionItem() }
    }
  }

  /// Get AI tasks that have been scored, ordered by score ascending (1 = most important)
  /// - Parameter minDate: If set, only return tasks created or due after this date
  func getScoredAITasks(limit: Int = 10000, minDate: Date? = nil) async throws -> [TaskActionItem] {
    let db = try await ensureInitialized()

    return try await db.read { database in
      var request =
        ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("completed") == false)
        .filter(Column("source") != "manual")
        .filter(Column("relevanceScore") != nil)

      if let minDate = minDate {
        // Task must be visible in UI: created or due within the date window
        request = request.filter(
          Column("createdAt") >= minDate || Column("dueAt") >= minDate
        )
      }

      let records =
        try request
        .order(Column("relevanceScore").asc)
        .limit(limit)
        .fetchAll(database)

      return records.map { $0.toTaskActionItem() }
    }
  }

  /// Get the top scored AI task with no due date (score 1 = most important)
  func getTopScoredNoDeadlineTask() async throws -> TaskActionItem? {
    let db = try await ensureInitialized()

    return try await db.read { database in
      guard
        let record =
          try ActionItemRecord
          .filter(Column("deleted") == false)
          .filter(Column("completed") == false)
          .filter(Column("source") != "manual")
          .filter(Column("relevanceScore") != nil)
          .filter(Column("dueAt") == nil)
          .order(Column("relevanceScore").asc)
          .limit(1)
          .fetchOne(database)
      else {
        return nil
      }
      return record.toTaskActionItem()
    }
  }

  // MARK: - Stats

  /// Get action item storage statistics
  func getStats() async throws -> (total: Int, completed: Int, pending: Int, unsynced: Int) {
    let db = try await ensureInitialized()

    return try await db.read { database in
      let total =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .fetchCount(database)

      let completed =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("completed") == true)
        .fetchCount(database)

      let pending =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("completed") == false)
        .fetchCount(database)

      let unsynced =
        try ActionItemRecord
        .filter(Column("deleted") == false)
        .filter(Column("backendSynced") == false)
        .fetchCount(database)

      return (total, completed, pending, unsynced)
    }
  }
}
