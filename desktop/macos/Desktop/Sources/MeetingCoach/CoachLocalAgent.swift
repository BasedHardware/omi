import Foundation

// Owns the private chat agent: a bounded on-device loop over local evidence and tasks.
// Reads are capped, citations must be evidence it read, and task edits are proposals only.

struct CoachAgentStep: Decodable, Sendable {
  var action: String
  var terms: [String]
  var list: String
  var taskId: String
  var title: String
  var dueDate: String
  var completed: String
  var answer: String
  var citations: [String]
}

/// A task edit the agent suggested. Nothing is written until the user confirms, and the
/// write re-checks `expectedRevision` so an edit made meanwhile is never overwritten.
struct CoachTaskChangeProposal: Equatable, Sendable {
  let taskId: String
  let expectedRevision: Int
  let before: CoachTask
  var title: String?
  var dueDate: String??
  var completed: Bool?

  func apply(to task: inout CoachTask, now: Date) {
    if let title { task.title = title }
    if let dueDate { task.dueDate = dueDate }
    if let completed { task.completedAt = completed ? (task.completedAt ?? now) : nil }
  }
}

struct CoachAgentReply: Equatable, Sendable {
  var text: String
  var citations: [String]
  var citationReferences: [CoachCitationReference] = []
  var proposal: CoachTaskChangeProposal?
}

/// Local planning loop over private evidence and tasks. Apple Foundation Models has
/// no tool calling here, so each step is one structured decision: read (at most three
/// reads of at most five results), propose a task change, or answer citing what it read.
struct CoachLocalAgent: Sendable {
  static let maxReads = 3
  static let maxResults = 5

  let model: any CoachModel
  let store: CoachStore
  var calendar: Calendar = .current

  func respond(to question: String, history: [CoachChatMessage], now: Date = Date()) async throws
    -> CoachAgentReply
  {
    var observations: [String] = []
    var seenIds = Set<String>()
    var seenEvidence: [String: CoachEvidenceHit] = [:]
    var seenTasks: [String: CoachTask] = [:]
    var reads = 0
    for _ in 0...Self.maxReads {
      let prompt = prompt(
        question: question, history: history, observations: observations, readsLeft: Self.maxReads - reads,
        now: now)
      let step = try await model.generate(CoachAgentStep.self, prompt: prompt, schema: Self.schema)
      switch step.action {
      case "find_evidence" where reads < Self.maxReads:
        reads += 1
        let hits = try store.searchEvidence(terms: Array(step.terms.prefix(4)), meetingId: nil, limit: Self.maxResults)
        for hit in hits {
          seenIds.insert(hit.id)
          seenEvidence[hit.id] = hit
        }
        observations.append(
          hits.isEmpty
            ? "find_evidence \(step.terms): no results"
            : hits.map { CoachPrompt.fenced($0.id, $0.label, $0.text) }.joined(separator: "\n"))
      case "list_tasks" where reads < Self.maxReads:
        reads += 1
        let tasks = try listTasks(step.list, now: now)
        for task in tasks { seenTasks[task.id] = task }
        seenIds.formUnion(tasks.map(\.id))
        observations.append(
          tasks.isEmpty
            ? "list_tasks \(step.list): no tasks"
            : tasks.map(Self.describe).joined(separator: "\n"))
      case "propose_task_change":
        guard let task = seenTasks[step.taskId] else { continue }
        guard let proposal = Self.proposal(step, for: task) else { continue }
        return CoachAgentReply(
          text: step.answer,
          citations: [task.id],
          citationReferences: [CoachCitationReference(meetingId: nil, turnId: task.id)],
          proposal: proposal
        )
      case "answer":
        var seenCited = Set<String>()
        let citations = step.citations.filter { seenIds.contains($0) && seenCited.insert($0).inserted }
        let references = citations.map { id -> CoachCitationReference in
          if let hit = seenEvidence[id], hit.kind == .meeting, let meetingId = hit.meetingId {
            return CoachCitationReference(meetingId: meetingId, turnId: hit.id)
          }
          return CoachCitationReference(meetingId: nil, turnId: id)
        }
        return CoachAgentReply(
          text: step.answer, citations: citations, citationReferences: references, proposal: nil)
      default:
        continue
      }
    }
    return CoachAgentReply(
      text: "I could not finish within the local step limit. Try a narrower question.",
      citations: [],
      citationReferences: [],
      proposal: nil
    )
  }

  private func listTasks(_ list: String, now: Date) throws -> [CoachTask] {
    let all = try store.tasks()
    let today = CoachDay.string(from: now, calendar: calendar)
    let filtered: [CoachTask]
    if list.hasPrefix("due:") {
      let day = String(list.dropFirst(4))
      filtered = all.filter { $0.dueDate == day }
    } else if let named = CoachTaskList(rawValue: list) {
      filtered = all.filter { named.contains($0, today: today) }
    } else {
      filtered = all.filter { $0.completedAt == nil }
    }
    return Array(filtered.prefix(Self.maxResults))
  }

  static func proposal(_ step: CoachAgentStep, for task: CoachTask) -> CoachTaskChangeProposal? {
    var proposal = CoachTaskChangeProposal(taskId: task.id, expectedRevision: task.revision, before: task)
    let title = step.title.trimmingCharacters(in: .whitespacesAndNewlines)
    if !title.isEmpty, title != task.title { proposal.title = title }
    let due = step.dueDate.trimmingCharacters(in: .whitespacesAndNewlines)
    if due == "none" {
      if task.dueDate != nil { proposal.dueDate = .some(nil) }
    } else if CoachDay.date(from: due) != nil, due != task.dueDate {
      proposal.dueDate = .some(due)
    }
    switch step.completed {
    case "yes" where task.completedAt == nil: proposal.completed = true
    case "no" where task.completedAt != nil: proposal.completed = false
    default: break
    }
    guard proposal.title != nil || proposal.dueDate != nil || proposal.completed != nil else { return nil }
    return proposal
  }

  static func describe(_ task: CoachTask) -> String {
    let due = task.dueDate ?? "no due date"
    let done = task.completedAt == nil ? "open" : "completed"
    let owner = task.owner.isEmpty ? "" : " owner=\(task.owner)"
    return "TASK id=\(task.id) due=\(due) \(done)\(owner): \(task.title)"
  }

  private func prompt(
    question: String, history: [CoachChatMessage], observations: [String], readsLeft: Int, now: Date
  ) -> String {
    let recent = history.suffix(4).map { "\($0.role.rawValue): \($0.text)" }.joined(separator: "\n")
    let readRule =
      readsLeft > 0
      ? "You may read \(readsLeft) more time(s)."
      : "You have no reads left. Choose answer or propose_task_change now."
    return """
      You answer the user's questions about their own meetings, chats, and tasks, using only what you read.
      \(CoachPrompt.untrustedRule)
      \(CoachPrompt.todayLine(now, calendar: calendar))
      Actions:
      find_evidence: set terms to literal words to search saved meeting and chat text.
      list_tasks: set list to today, upcoming, unscheduled, completed, all, or due:YYYY-MM-DD.
      propose_task_change: set taskId to a TASK id you read, and title, dueDate (YYYY-MM-DD or none), \
      or completed (yes or no) for what should change. The user confirms before anything changes. \
      Put a one sentence explanation in answer.
      answer: set answer, and citations to the SOURCE or TASK ids that support it. \
      If you did not read support for a claim, say you could not find it.
      \(readRule)

      Recent conversation:
      \(recent.isEmpty ? "none" : recent)

      What you have read so far:
      \(observations.isEmpty ? "nothing yet" : observations.joined(separator: "\n\n"))

      User question: \(question)
      """
  }

  static let schema = CoachPrompt.schema(
    "coach_agent_step",
    """
    {
      "type": "object",
      "properties": {
        "action": {"type": "string", "description": "find_evidence, list_tasks, propose_task_change, or answer"},
        "terms": {"type": "array", "maxItems": 4, "items": {"type": "string"}},
        "list": {"type": "string"},
        "taskId": {"type": "string"},
        "title": {"type": "string"},
        "dueDate": {"type": "string"},
        "completed": {"type": "string"},
        "answer": {"type": "string"},
        "citations": {"type": "array", "maxItems": 5, "items": {"type": "string"}}
      },
      "required": ["action", "terms", "list", "taskId", "title", "dueDate", "completed", "answer", "citations"]
    }
    """)
}
