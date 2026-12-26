import Foundation
@preconcurrency import GRDB

// MARK: - Action Item Record

enum TaskEditField: String {
  case description, dueAt, priority, recurrenceRule, metadata, completed
}

/// Database record for action items/tasks with bidirectional sync support
/// Stores tasks from both local extraction (screenshots) and backend API
struct ActionItemRecord: Codable, FetchableRecord, PersistableRecord, Identifiable {
  var id: Int64?

  // Backend sync fields
  var backendId: String?  // Server action item ID
  var backendSynced: Bool

  // Core ActionItem fields
  var description: String
  var completed: Bool
  var deleted: Bool
  var source: String?  // screenshot, conversation, omi
  var conversationId: String?
  var priority: String?  // high, medium, low
  var category: String?
  var tagsJson: String?  // JSON array: ["work", "code"]
  var deletedBy: String?  // "user", "ai_dedup"
  var dueAt: Date?
  var completedAt: Date?
  var recurrenceRule: String?  // "daily", "weekdays", "weekly", "biweekly", "monthly"
  var recurrenceParentId: String?  // ID of original parent task in recurrence chain
  var canonicalTaskId: String?
  var taskStatus: String?
  var taskOwner: String?
  var goalId: String?
  var workstreamId: String?
  var dueConfidence: Double?
  var provenanceJson: String?
  var supersededBy: String?
  var isLocked: Bool?

  // Desktop extraction fields
  var screenshotId: Int64?
  var confidence: Double?
  var sourceApp: String?
  var windowTitle: String?
  var contextSummary: String?
  var currentActivity: String?
  var metadataJson: String?  // Additional extraction metadata
  var embedding: Data?  // 3072 Float32s for vector search (Gemini embedding-001)

  // Ordering (synced to backend)
  var sortOrder: Int?  // Sort position within category
  var indentLevel: Int?  // 0-3 indent depth

  // Prioritization
  var relevanceScore: Int?  // 0-100 score from TaskPrioritizationService
  var scoredAt: Date?  // When the score was last computed

  // Agent session persistence (local-only, not synced to backend)
  var agentStatus: String?  // "pending", "processing", "editing", "completed", "failed"
  var agentSessionName: String?  // tmux session name
  var agentPrompt: String?  // Prompt sent to Claude
  var agentPlan: String?  // Claude's response/plan
  var agentStartedAt: Date?  // When agent was launched
  var agentCompletedAt: Date?  // When agent finished
  var agentEditedFilesJson: String?  // JSON array of edited file paths

  // Chat session (local-only, not synced to backend)
  var chatSessionId: String?  // Firestore chat session ID for task-scoped chat

  // User edits the server has not acknowledged (local-only), as `TaskEditField` names.
  var pendingEditFields: String?
  /// When the waiting `completed` change was made, in the server's order of changes to this task.
  var completionChangedAt: Date?
  /// Names the occurrence this task follows, so one finish makes one next task (local-only).
  var repeatKey: String?

  // Promotion tracking
  var fromStaged: Bool  // Whether this task was promoted from staged_tasks

  // Timestamps
  var createdAt: Date
  var updatedAt: Date

  static let databaseTableName = "action_items"

  // MARK: - Initialization

  init(
    id: Int64? = nil,
    backendId: String? = nil,
    backendSynced: Bool = false,
    description: String,
    completed: Bool = false,
    deleted: Bool = false,
    source: String? = nil,
    conversationId: String? = nil,
    priority: String? = nil,
    category: String? = nil,
    tagsJson: String? = nil,
    deletedBy: String? = nil,
    dueAt: Date? = nil,
    completedAt: Date? = nil,
    recurrenceRule: String? = nil,
    recurrenceParentId: String? = nil,
    canonicalTaskId: String? = nil,
    taskStatus: String? = nil,
    taskOwner: String? = nil,
    goalId: String? = nil,
    workstreamId: String? = nil,
    dueConfidence: Double? = nil,
    provenanceJson: String? = nil,
    supersededBy: String? = nil,
    isLocked: Bool? = false,
    screenshotId: Int64? = nil,
    confidence: Double? = nil,
    sourceApp: String? = nil,
    windowTitle: String? = nil,
    contextSummary: String? = nil,
    currentActivity: String? = nil,
    metadataJson: String? = nil,
    embedding: Data? = nil,
    sortOrder: Int? = nil,
    indentLevel: Int? = nil,
    relevanceScore: Int? = nil,
    scoredAt: Date? = nil,
    agentStatus: String? = nil,
    agentSessionName: String? = nil,
    agentPrompt: String? = nil,
    agentPlan: String? = nil,
    agentStartedAt: Date? = nil,
    agentCompletedAt: Date? = nil,
    agentEditedFilesJson: String? = nil,
    chatSessionId: String? = nil,
    fromStaged: Bool = false,
    createdAt: Date = Date(),
    updatedAt: Date = Date()
  ) {
    self.id = id
    self.backendId = backendId
    self.backendSynced = backendSynced
    self.description = description
    self.completed = completed
    self.deleted = deleted
    self.source = source
    self.conversationId = conversationId
    self.priority = priority
    self.category = category
    self.tagsJson = tagsJson
    self.deletedBy = deletedBy
    self.dueAt = dueAt
    self.completedAt = completedAt
    self.recurrenceRule = recurrenceRule
    self.recurrenceParentId = recurrenceParentId
    self.canonicalTaskId = canonicalTaskId
    self.taskStatus = taskStatus
    self.taskOwner = taskOwner
    self.goalId = goalId
    self.workstreamId = workstreamId
    self.dueConfidence = dueConfidence
    self.provenanceJson = provenanceJson
    self.supersededBy = supersededBy
    self.isLocked = isLocked
    self.screenshotId = screenshotId
    self.confidence = confidence
    self.sourceApp = sourceApp
    self.windowTitle = windowTitle
    self.contextSummary = contextSummary
    self.currentActivity = currentActivity
    self.metadataJson = metadataJson
    self.embedding = embedding
    self.sortOrder = sortOrder
    self.indentLevel = indentLevel
    self.relevanceScore = relevanceScore
    self.scoredAt = scoredAt
    self.agentStatus = agentStatus
    self.agentSessionName = agentSessionName
    self.agentPrompt = agentPrompt
    self.agentPlan = agentPlan
    self.agentStartedAt = agentStartedAt
    self.agentCompletedAt = agentCompletedAt
    self.agentEditedFilesJson = agentEditedFilesJson
    self.chatSessionId = chatSessionId
    self.fromStaged = fromStaged
    self.createdAt = createdAt
    self.updatedAt = updatedAt
  }

  // MARK: - Persistence Callbacks

  mutating func didInsert(_ inserted: InsertionSuccess) {
    id = inserted.rowID
  }

  // MARK: - Metadata Helpers

  /// Get metadata as dictionary
  var metadata: [String: Any]? {
    guard let json = metadataJson,
      let data = json.data(using: .utf8),
      let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    else { return nil }
    return dict
  }

  /// Set metadata from dictionary
  mutating func setMetadata(_ metadata: [String: Any]?) {
    guard let metadata = metadata,
      let data = try? JSONSerialization.data(withJSONObject: metadata),
      let json = String(data: data, encoding: .utf8)
    else {
      metadataJson = nil
      return
    }
    metadataJson = json
  }

  // MARK: - Source Classification

  /// Parsed source classification from metadata
  var sourceClassification: TaskSourceClassification? {
    guard let meta = metadata,
      let cat = meta["source_category"] as? String,
      let sub = meta["source_subcategory"] as? String
    else { return nil }
    return TaskSourceClassification.from(category: cat, subcategory: sub)
  }

  /// Sent with every attempt to create this task, so a retry after a lost reply is not a second
  /// task. Read it from the stored row: the database rounds `createdAt`.
  var creationKey: String? {
    repeatKey ?? id.map { "mac-task-\($0)-\(Int64((createdAt.timeIntervalSince1970 * 1000).rounded()))" }
  }

  /// Whether this unsent row may be the task the server lists as `item`, given equal text. Every
  /// occurrence of a repeating task has the same text, so there the due date must match as well:
  /// taking an earlier, finished occurrence for the next one would end the series.
  func canBeServerCopy(_ item: TaskActionItem) -> Bool {
    guard !(recurrenceRule ?? "").isEmpty else { return true }
    guard let dueAt, let remote = item.dueAt else { return dueAt == item.dueAt }
    return abs(dueAt.timeIntervalSince(remote)) < 1
  }

  // MARK: - Pending Edits

  var pendingEdits: Set<TaskEditField> {
    get { Set((pendingEditFields ?? "").split(separator: ",").compactMap { TaskEditField(rawValue: String($0)) }) }
    set {
      pendingEditFields = newValue.isEmpty ? nil : newValue.map(\.rawValue).sorted().joined(separator: ",")
      if !newValue.contains(.completed) { completionChangedAt = nil }
    }
  }

  /// The user finished or reopened the task here, and the server has not answered for it.
  mutating func setCompletedHere(_ completed: Bool) {
    self.completed = completed
    pendingEdits.insert(.completed)
    completionChangedAt = max(Date(), updatedAt)
  }

  /// The user-editable fields in which this row differs from what the server holds. Metadata is
  /// compared as text, so an equal value written differently counts as an edit.
  func edits(since server: TaskActionItem) -> Set<TaskEditField> {
    var fields: Set<TaskEditField> = []
    if description.trimmingCharacters(in: .whitespacesAndNewlines)
      != server.description.trimmingCharacters(in: .whitespacesAndNewlines)
    {
      fields.insert(.description)
    }
    if completed != server.completed { fields.insert(.completed) }
    if let priority, priority != server.priority { fields.insert(.priority) }
    if (recurrenceRule ?? "") != (server.recurrenceRule ?? "") { fields.insert(.recurrenceRule) }
    if metadataJson != server.metadata { fields.insert(.metadata) }
    switch (dueAt, server.dueAt) {
    case (nil, nil): break
    case (let local?, let remote?) where abs(local.timeIntervalSince(remote)) < 1: break
    default: fields.insert(.dueAt)
    }
    return fields
  }

  func hasSame(_ field: TaskEditField, as other: ActionItemRecord) -> Bool {
    switch field {
    case .description: return description == other.description
    case .dueAt: return dueAt == other.dueAt
    case .priority: return priority == other.priority
    case .recurrenceRule: return recurrenceRule == other.recurrenceRule
    case .metadata: return metadataJson == other.metadataJson
    case .completed: return completed == other.completed
    }
  }

  /// Take the server's finished state, unless one set here is waiting and nobody changed it since.
  mutating func takeCompletion(from server: TaskActionItem) {
    guard pendingEdits.contains(.completed) else {
      completed = server.completed
      return
    }
    guard completed != server.completed else { return }
    if completionWasChangedLater(in: server) {
      completed = server.completed
      pendingEdits.remove(.completed)
    } else {
      keepCompletion(past: server)
    }
  }

  /// The waiting finished state still stands after the change `server` reports. One millisecond is
  /// added because the database stores no finer time than that, and drops the rest.
  mutating func keepCompletion(past server: TaskActionItem) {
    guard let changed = completionChangedAt, let updated = server.updatedAt else { return }
    completionChangedAt = max(changed, updated.addingTimeInterval(0.001))
  }

  /// The server reports one time for all changes to a task. A finish carries its own time; a reopened
  /// task is known by a later change that no other field accounts for.
  private func completionWasChangedLater(in server: TaskActionItem) -> Bool {
    guard let updated = server.updatedAt else { return false }
    let changedHere = completionChangedAt ?? updatedAt
    guard updated > changedHere else { return false }
    if server.completed { return (server.completedAt ?? updated) > changedHere }
    return edits(since: server).subtracting(pendingEdits).isEmpty
      && goalId == server.goalId && workstreamId == server.workstreamId
      && (server.sortOrder == nil || sortOrder == server.sortOrder)
      && (server.indentLevel == nil || indentLevel == server.indentLevel)
  }

  /// Link this unsent row to the task the server made from it. What was changed here after it was
  /// sent stays pending. Returns whether the server already has a finish made here.
  mutating func bind(to created: TaskActionItem) -> Bool {
    guard (backendId ?? "").isEmpty else { return false }
    let marked = pendingEdits
    let changedAt = completionChangedAt
    pendingEdits = marked.intersection(edits(since: created))
    if pendingEdits.contains(.completed) {
      completionChangedAt = changedAt
      keepCompletion(past: created)
    } else {
      completed = created.completed
    }
    backendId = created.id
    backendSynced = true
    return marked.contains(.completed) && completed && created.completed
  }

  /// The next occurrence of this finished repeating task. Its key comes from this task alone, so every
  /// path and every Mac that settles the finish means the same next task, also when one moved the date.
  /// Each occurrence is a task of its own; only finishing one again after reopening it meets its key twice.
  func nextOccurrence(now: Date = Date(), calendar: Calendar = .current) -> ActionItemRecord? {
    let backendId = self.backendId.flatMap { $0.isEmpty ? nil : $0 }
    guard completed, !deleted, let parent = backendId ?? creationKey, let rule = recurrenceRule, !rule.isEmpty,
      let due = TaskRecurrenceDatePolicy.nextDueDate(from: dueAt ?? now, rule: rule, now: now, calendar: calendar)
    else { return nil }
    var next = ActionItemRecord(
      description: description,
      source: "recurring",
      priority: priority,
      category: category,
      dueAt: due,
      recurrenceRule: rule,
      recurrenceParentId: recurrenceParentId ?? backendId
    )
    next.repeatKey = "mac-repeat-\(parent)"
    return next
  }

  // MARK: - Tag Helpers

  /// Get tags as array (decoded from JSON)
  var tags: [String] {
    guard let json = tagsJson,
      let data = json.data(using: .utf8),
      let array = try? JSONDecoder().decode([String].self, from: data)
    else { return [] }
    return array
  }

  /// Set tags from array
  mutating func setTags(_ tags: [String]) {
    if tags.isEmpty {
      tagsJson = nil
    } else if let data = try? JSONEncoder().encode(tags),
      let json = String(data: data, encoding: .utf8)
    {
      tagsJson = json
    }
  }

  /// Check if record has a specific tag
  func hasTag(_ tag: String) -> Bool {
    tags.contains(tag)
  }

  // MARK: - Agent Edited Files Helpers

  /// Get edited files as array (decoded from JSON)
  var agentEditedFiles: [String] {
    guard let json = agentEditedFilesJson,
      let data = json.data(using: .utf8),
      let array = try? JSONDecoder().decode([String].self, from: data)
    else { return [] }
    return array
  }

  /// Set edited files from array
  mutating func setAgentEditedFiles(_ files: [String]) {
    if files.isEmpty {
      agentEditedFilesJson = nil
    } else if let data = try? JSONEncoder().encode(files),
      let json = String(data: data, encoding: .utf8)
    {
      agentEditedFilesJson = json
    }
  }

  // MARK: - Relationships

  static let screenshot = belongsTo(Screenshot.self)

  var screenshot: QueryInterfaceRequest<Screenshot> {
    request(for: ActionItemRecord.screenshot)
  }
}

// MARK: - ActionItem Conversion

extension ActionItemRecord {
  /// Create a local record from an ActionItem (for caching API responses)
  static func from(_ item: ActionItem, conversationId: String? = nil) -> ActionItemRecord {
    return ActionItemRecord(
      backendId: item.id,
      backendSynced: true,
      description: item.description,
      completed: item.completed,
      deleted: item.deleted,
      source: nil,  // Not available from ActionItem
      conversationId: conversationId,
      priority: nil,  // Not in current ActionItem struct
      category: nil,  // Not in current ActionItem struct
      dueAt: nil,  // Not in current ActionItem struct
      screenshotId: nil,
      confidence: nil,
      sourceApp: nil,
      contextSummary: nil,
      currentActivity: nil,
      metadataJson: nil,
      createdAt: Date(),
      updatedAt: Date()
    )
  }

  /// Create a local record from a TaskActionItem (for caching API responses with full data)
  static func from(_ item: TaskActionItem) -> ActionItemRecord {
    // Build tagsJson from item.tags
    let tagsJson: String?
    let itemTags = item.tags
    if !itemTags.isEmpty,
      let data = try? JSONEncoder().encode(itemTags),
      let json = String(data: data, encoding: .utf8)
    {
      tagsJson = json
    } else {
      tagsJson = nil
    }

    let provenanceJson = item.provenance.flatMap { try? JSONEncoder().encode($0) }
      .flatMap { String(data: $0, encoding: .utf8) }
    return ActionItemRecord(
      backendId: item.id,
      backendSynced: true,
      description: item.description,
      completed: item.completed,
      deleted: item.isRetired,
      source: item.source,
      conversationId: item.conversationId,
      priority: item.priority,
      category: item.category,
      tagsJson: tagsJson,
      deletedBy: item.deletedBy,
      dueAt: item.dueAt,
      completedAt: item.completedAt,
      recurrenceRule: item.recurrenceRule,
      recurrenceParentId: item.recurrenceParentId,
      canonicalTaskId: item.taskId,
      taskStatus: item.taskStatus,
      taskOwner: item.taskOwner,
      goalId: item.goalId,
      workstreamId: item.workstreamId,
      dueConfidence: item.dueConfidence,
      provenanceJson: provenanceJson,
      supersededBy: item.supersededBy,
      isLocked: item.isLocked,
      screenshotId: nil,
      confidence: nil,
      sourceApp: item.sourceApp,
      windowTitle: item.windowTitle,
      contextSummary: nil,
      currentActivity: nil,
      metadataJson: item.metadata,
      sortOrder: item.sortOrder,
      indentLevel: item.indentLevel,
      relevanceScore: item.relevanceScore,
      fromStaged: item.fromStaged ?? false,
      createdAt: item.createdAt,
      updatedAt: item.updatedAt ?? item.createdAt
    )
  }

  /// Update this record from an ActionItem (preserving local id and screenshotId)
  mutating func updateFrom(_ item: ActionItem) {
    self.backendId = item.id
    self.backendSynced = true
    self.description = item.description
    self.completed = item.completed
    self.deleted = item.deleted
    self.updatedAt = Date()
  }

  /// Update this record from a TaskActionItem (preserving local id and screenshotId)
  /// Note: Agent fields (agentStatus, agentSessionName, etc.) are NOT overwritten here.
  /// They are local-only state managed by TaskAgentManager and persisted separately.
  mutating func updateFrom(_ item: TaskActionItem) {
    takeCompletion(from: item)
    let beforeSync = self
    defer { restorePendingEdits(from: beforeSync) }
    self.backendId = item.id
    self.backendSynced = true
    self.description = item.description
    self.deleted = item.isRetired
    // The backend has no `deleted_by` field, so a server row always reports nil here.
    // Retirement provenance ("user" / "ai_dedup" / "staged") is local-only state: taking
    // the server's nil re-attributed every user deletion to the AI on the next hydration.
    // A task the server reports as live has no retirement left to attribute.
    if let itemDeletedBy = item.deletedBy {
      self.deletedBy = itemDeletedBy
    } else if !self.deleted {
      self.deletedBy = nil
    }
    self.source = item.source
    self.conversationId = item.conversationId
    self.priority = item.priority
    self.category = item.category
    self.dueAt = item.dueAt
    self.completedAt = item.completedAt
    self.recurrenceRule = item.recurrenceRule
    self.recurrenceParentId = item.recurrenceParentId
    self.canonicalTaskId = item.taskId
    self.taskStatus = item.taskStatus
    self.taskOwner = item.taskOwner
    self.goalId = item.goalId
    self.workstreamId = item.workstreamId
    self.dueConfidence = item.dueConfidence
    self.provenanceJson = item.provenance.flatMap { try? JSONEncoder().encode($0) }
      .flatMap { String(data: $0, encoding: .utf8) }
    self.supersededBy = item.supersededBy
    self.isLocked = item.isLocked
    self.metadataJson = item.metadata
    if let staged = item.fromStaged {
      self.fromStaged = staged
    }

    // Only update updatedAt if the incoming timestamp is newer than local
    // This prevents sync from resetting local timestamps when backend data hasn't changed
    let incomingTimestamp = item.updatedAt ?? item.createdAt
    if incomingTimestamp > self.updatedAt {
      self.updatedAt = incomingTimestamp
    }

    // Sync tags from TaskActionItem
    let itemTags = item.tags
    if !itemTags.isEmpty,
      let data = try? JSONEncoder().encode(itemTags),
      let json = String(data: data, encoding: .utf8)
    {
      self.tagsJson = json
    }

    // Adopt API score when local record has none (avoids overwriting recent Gemini re-ranking)
    if self.relevanceScore == nil, let apiScore = item.relevanceScore {
      self.relevanceScore = apiScore
    }

    // Sync sort order and indent level from backend
    if let apiSortOrder = item.sortOrder {
      self.sortOrder = apiSortOrder
    }
    if let apiIndentLevel = item.indentLevel {
      self.indentLevel = apiIndentLevel
    }
  }

  /// An edit still waiting to be sent outranks the server's older value for that field.
  private mutating func restorePendingEdits(from local: ActionItemRecord) {
    let pending = local.pendingEdits
    if pending.contains(.description) { description = local.description }
    if pending.contains(.dueAt) { dueAt = local.dueAt }
    if pending.contains(.priority) { priority = local.priority }
    if pending.contains(.recurrenceRule) { recurrenceRule = local.recurrenceRule }
    if pending.contains(.metadata) { metadataJson = local.metadataJson }
  }

  /// Convert to ActionItem for UI display (simplified)
  func toActionItem() -> ActionItem {
    return ActionItem(
      description: description,
      completed: completed,
      deleted: deleted
    )
  }

  /// Convert to TaskActionItem for UI display (full data)
  /// Uses backendId if available, otherwise generates a local ID
  func toTaskActionItem() -> TaskActionItem {
    // Use backendId if available, otherwise use local ID prefixed with "local_"
    let taskId = backendId ?? "local_\(id ?? 0)"

    // Ensure metadata contains tags and window_title for TaskActionItem computed properties
    var finalMetadata = metadataJson
    let recordTags = tags
    let needsTagsUpdate = !recordTags.isEmpty
    let needsWindowTitleUpdate = windowTitle != nil

    if needsTagsUpdate || needsWindowTitleUpdate {
      var metaDict = metadata ?? [:]
      if needsTagsUpdate {
        metaDict["tags"] = recordTags
      }
      if let wt = windowTitle {
        metaDict["window_title"] = wt
      }
      if let data = try? JSONSerialization.data(withJSONObject: metaDict),
        let json = String(data: data, encoding: .utf8)
      {
        finalMetadata = json
      }
    }

    return TaskActionItem(
      id: taskId,
      description: description,
      completed: completed,
      createdAt: createdAt,
      updatedAt: updatedAt,
      dueAt: dueAt,
      completedAt: completedAt,
      conversationId: conversationId,
      source: source,
      priority: priority,
      metadata: finalMetadata,
      category: category,
      deleted: deleted,
      deletedBy: deletedBy,
      deletedAt: nil,  // Not stored locally
      deletedReason: nil,  // Not stored locally
      keptTaskId: nil,  // Not stored locally
      goalId: goalId,
      fromStaged: fromStaged,
      recurrenceRule: recurrenceRule,
      recurrenceParentId: recurrenceParentId,
      taskId: canonicalTaskId,
      taskStatus: taskStatus,
      taskOwner: taskOwner,
      workstreamId: workstreamId,
      dueConfidence: dueConfidence,
      provenance: provenanceJson.flatMap { $0.data(using: .utf8) }
        .flatMap { try? JSONDecoder().decode([OmiAPI.EvidenceRef].self, from: $0) },
      supersededBy: supersededBy,
      isLocked: isLocked ?? false,
      sortOrder: sortOrder,
      indentLevel: indentLevel,
      relevanceScore: relevanceScore,
      contextSummary: contextSummary,
      currentActivity: currentActivity,
      agentEditedFiles: agentEditedFiles.isEmpty ? nil : agentEditedFiles,
      agentStatus: agentStatus,
      agentPrompt: agentPrompt,
      agentPlan: agentPlan,
      agentSessionId: agentSessionName,
      agentStartedAt: agentStartedAt,
      agentCompletedAt: agentCompletedAt,
      chatSessionId: chatSessionId
    )
  }
}

// MARK: - Staged Task Record

/// Database record for staged tasks awaiting promotion to action_items.
/// Same schema as ActionItemRecord but without agent fields, stored in "staged_tasks" table.
struct StagedTaskRecord: Codable, FetchableRecord, PersistableRecord, Identifiable {
  var id: Int64?

  // Backend sync fields
  var backendId: String?
  var backendSynced: Bool

  // Core fields
  var description: String
  var completed: Bool
  var deleted: Bool
  var source: String?
  var conversationId: String?
  var priority: String?
  var category: String?
  var tagsJson: String?
  var deletedBy: String?
  var dueAt: Date?

  // Desktop extraction fields
  var screenshotId: Int64?
  var confidence: Double?
  var sourceApp: String?
  var windowTitle: String?
  var contextSummary: String?
  var currentActivity: String?
  var metadataJson: String?
  var embedding: Data?

  // Prioritization
  var relevanceScore: Int?
  var scoredAt: Date?

  // Timestamps
  var createdAt: Date
  var updatedAt: Date

  static let databaseTableName = "staged_tasks"

  init(
    id: Int64? = nil,
    backendId: String? = nil,
    backendSynced: Bool = false,
    description: String,
    completed: Bool = false,
    deleted: Bool = false,
    source: String? = nil,
    conversationId: String? = nil,
    priority: String? = nil,
    category: String? = nil,
    tagsJson: String? = nil,
    deletedBy: String? = nil,
    dueAt: Date? = nil,
    screenshotId: Int64? = nil,
    confidence: Double? = nil,
    sourceApp: String? = nil,
    windowTitle: String? = nil,
    contextSummary: String? = nil,
    currentActivity: String? = nil,
    metadataJson: String? = nil,
    embedding: Data? = nil,
    relevanceScore: Int? = nil,
    scoredAt: Date? = nil,
    createdAt: Date = Date(),
    updatedAt: Date = Date()
  ) {
    self.id = id
    self.backendId = backendId
    self.backendSynced = backendSynced
    self.description = description
    self.completed = completed
    self.deleted = deleted
    self.source = source
    self.conversationId = conversationId
    self.priority = priority
    self.category = category
    self.tagsJson = tagsJson
    self.deletedBy = deletedBy
    self.dueAt = dueAt
    self.screenshotId = screenshotId
    self.confidence = confidence
    self.sourceApp = sourceApp
    self.windowTitle = windowTitle
    self.contextSummary = contextSummary
    self.currentActivity = currentActivity
    self.metadataJson = metadataJson
    self.embedding = embedding
    self.relevanceScore = relevanceScore
    self.scoredAt = scoredAt
    self.createdAt = createdAt
    self.updatedAt = updatedAt
  }

  mutating func didInsert(_ inserted: InsertionSuccess) {
    id = inserted.rowID
  }

  // MARK: - Metadata Helpers

  var metadata: [String: Any]? {
    guard let json = metadataJson,
      let data = json.data(using: .utf8),
      let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    else { return nil }
    return dict
  }

  mutating func setMetadata(_ metadata: [String: Any]?) {
    guard let metadata = metadata,
      let data = try? JSONSerialization.data(withJSONObject: metadata),
      let json = String(data: data, encoding: .utf8)
    else {
      metadataJson = nil
      return
    }
    metadataJson = json
  }

  // MARK: - Tag Helpers

  var tags: [String] {
    guard let json = tagsJson,
      let data = json.data(using: .utf8),
      let array = try? JSONDecoder().decode([String].self, from: data)
    else { return [] }
    return array
  }

  mutating func setTags(_ tags: [String]) {
    if tags.isEmpty {
      tagsJson = nil
    } else if let data = try? JSONEncoder().encode(tags),
      let json = String(data: data, encoding: .utf8)
    {
      tagsJson = json
    }
  }

  // MARK: - Conversions

  /// Convert to TaskActionItem for UI/API use
  func toTaskActionItem() -> TaskActionItem {
    let taskId = backendId ?? "staged_\(id ?? 0)"

    var finalMetadata = metadataJson
    let recordTags = tags
    if !recordTags.isEmpty || windowTitle != nil {
      var metaDict = self.metadata ?? [:]
      if !recordTags.isEmpty { metaDict["tags"] = recordTags }
      if let wt = windowTitle { metaDict["window_title"] = wt }
      if let data = try? JSONSerialization.data(withJSONObject: metaDict),
        let json = String(data: data, encoding: .utf8)
      {
        finalMetadata = json
      }
    }

    return TaskActionItem(
      id: taskId,
      description: description,
      completed: completed,
      createdAt: createdAt,
      updatedAt: updatedAt,
      dueAt: dueAt,
      completedAt: nil,
      conversationId: conversationId,
      source: source,
      priority: priority,
      metadata: finalMetadata,
      category: category,
      deleted: deleted,
      deletedBy: deletedBy,
      deletedAt: nil,
      deletedReason: nil,
      keptTaskId: nil,
      sortOrder: nil,
      indentLevel: nil,
      relevanceScore: relevanceScore,
      contextSummary: contextSummary,
      currentActivity: currentActivity,
      agentEditedFiles: nil,
      agentStatus: nil,
      agentPrompt: nil,
      agentPlan: nil,
      agentSessionId: nil,
      agentStartedAt: nil,
      agentCompletedAt: nil,
      chatSessionId: nil
    )
  }

  /// Create from ActionItemRecord (for migration)
  static func from(_ record: ActionItemRecord) -> StagedTaskRecord {
    return StagedTaskRecord(
      backendId: nil,  // Will get new backendId when synced to staged_tasks
      backendSynced: false,
      description: record.description,
      completed: record.completed,
      deleted: record.deleted,
      source: record.source,
      conversationId: record.conversationId,
      priority: record.priority,
      category: record.category,
      tagsJson: record.tagsJson,
      deletedBy: record.deletedBy,
      dueAt: record.dueAt,
      screenshotId: record.screenshotId,
      confidence: record.confidence,
      sourceApp: record.sourceApp,
      windowTitle: record.windowTitle,
      contextSummary: record.contextSummary,
      currentActivity: record.currentActivity,
      metadataJson: record.metadataJson,
      embedding: record.embedding,
      relevanceScore: record.relevanceScore,
      scoredAt: record.scoredAt,
      createdAt: record.createdAt,
      updatedAt: record.updatedAt
    )
  }

  /// Create from a TaskActionItem (for caching API responses)
  static func from(_ item: TaskActionItem) -> StagedTaskRecord {
    let tagsJson: String?
    let itemTags = item.tags
    if !itemTags.isEmpty,
      let data = try? JSONEncoder().encode(itemTags),
      let json = String(data: data, encoding: .utf8)
    {
      tagsJson = json
    } else {
      tagsJson = nil
    }

    return StagedTaskRecord(
      backendId: item.id,
      backendSynced: true,
      description: item.description,
      completed: item.completed,
      deleted: item.isRetired,
      source: item.source,
      conversationId: item.conversationId,
      priority: item.priority,
      category: item.category,
      tagsJson: tagsJson,
      deletedBy: item.deletedBy,
      dueAt: item.dueAt,
      screenshotId: nil,
      confidence: nil,
      sourceApp: item.sourceApp,
      windowTitle: item.windowTitle,
      contextSummary: nil,
      currentActivity: nil,
      metadataJson: item.metadata,
      relevanceScore: item.relevanceScore,
      createdAt: item.createdAt,
      updatedAt: item.updatedAt ?? item.createdAt
    )
  }
}

// MARK: - TableDocumented

extension ActionItemRecord: TableDocumented {
  static var tableDescription: String { ChatPrompts.tableAnnotations["action_items"]! }
  static var columnDescriptions: [String: String] { ChatPrompts.columnAnnotations["action_items"] ?? [:] }
}

extension StagedTaskRecord: TableDocumented {
  static var tableDescription: String { ChatPrompts.tableAnnotations["staged_tasks"]! }
  static var columnDescriptions: [String: String] { ChatPrompts.columnAnnotations["staged_tasks"] ?? [:] }
}

// MARK: - Action Item Storage Error

enum ActionItemStorageError: LocalizedError {
  case databaseNotInitialized
  case recordNotFound
  case syncFailed(String)

  var errorDescription: String? {
    switch self {
    case .databaseNotInitialized:
      return "Action item storage database is not initialized"
    case .recordNotFound:
      return "Action item record not found"
    case .syncFailed(let message):
      return "Sync failed: \(message)"
    }
  }
}
