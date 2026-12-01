import Foundation
import GRDB

// Owns the private coach's identity and persisted record types.
// The coach runs only under its own bundle identifier and never shares main Omi records.

enum PrivateCoachIdentity {
  static let bundleIdentifier = "com.omi.omi-coach"

  static func isPrivateCoach(bundleIdentifier: String?) -> Bool {
    bundleIdentifier == Self.bundleIdentifier
  }
}

enum CoachSessionStyle: String, Codable, CaseIterable, Sendable {
  case meeting
  case interview

  var title: String {
    switch self {
    case .meeting: "Meeting"
    case .interview: "Interview"
    }
  }
}

/// Audio source of a committed turn. The system tap carries whatever the Mac plays,
/// so it names a channel, never a person.
enum CoachChannel: String, Codable, CaseIterable, Sendable {
  case microphone
  case system

  var title: String {
    switch self {
    case .microphone: "Microphone"
    case .system: "System audio"
    }
  }
}

enum CoachMeetingState: String, Codable, Sendable {
  case active
  case ended
  /// Reopened after a crash or forced quit. Never an upload job.
  case interrupted
}

enum CoachExtractionState: String, Codable, Sendable {
  case notProcessed
  case processed
  case failed
}

enum CoachSegmentKind: String, Codable, Sendable {
  case speech
  /// A window the recognizer failed on. Shown so a lost turn is visible.
  case gap
}

enum CoachSourceKind: String, Codable, Sendable {
  case meeting
  case chat
}

enum CoachCandidateState: String, Codable, Sendable {
  case pending
  case accepted
  case dismissed
}

enum CoachChatRole: String, Codable, Sendable {
  case user
  case assistant
}

struct CoachMeeting: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "meeting"

  var id: String
  var title: String
  var style: CoachSessionStyle
  var goal: String
  var examples: String
  var startedAt: Date
  var endedAt: Date?
  var state: CoachMeetingState
  var usesMicrophone: Bool
  var usesSystemAudio: Bool
  var extractionCursor: Int
  var extraction: CoachExtractionState
}

struct CoachSegment: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "segment"

  var id: String
  var meetingId: String
  var seq: Int
  var channel: CoachChannel
  var startOffset: Double
  var endOffset: Double
  var text: String
  var kind: CoachSegmentKind
  var committedAt: Date
}

struct CoachCandidate: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "candidate"

  var id: String
  /// Stable dedup scope: `meeting:<id>` or `chat:<app bundle id>` / `chat:<app bundle id>:<normalized room>`.
  var sourceKey: String
  var sourceKind: CoachSourceKind
  var meetingId: String?
  /// Segment ID for meetings; capture ID for chat windows.
  var evidenceId: String
  var sourceLabel: String
  var quote: String
  var title: String
  var owner: String
  /// Local calendar day, `yyyy-MM-dd`.
  var dueDate: String?
  var fingerprint: String
  var state: CoachCandidateState
  var taskId: String?
  /// Validated existing candidate ID in the same scope that this candidate semantically duplicates.
  var canonicalCandidateId: String?
  var capturedAt: Date
  var createdAt: Date

  static func chatSourceKey(appBundleID: String, roomTitle: String = "") -> String {
    let room = CoachText.normalized(roomTitle)
    return room.isEmpty ? "chat:\(appBundleID)" : "chat:\(appBundleID):\(room)"
  }
}

/// A prior candidate in the same room/meeting scope passed to the local model as deduplication context.
struct CoachPriorCandidate: Equatable, Sendable {
  var id: String
  var state: CoachCandidateState
  var title: String
  var quote: String
}

/// Editable draft for a pending candidate in the Review tab, shared between single-row and bulk actions.
struct CoachCandidateDraft: Equatable, Sendable {
  var candidateId: String
  var title: String
  var owner: String
  var dueDate: String?

  init(candidate: CoachCandidate) {
    self.candidateId = candidate.id
    self.title = candidate.title
    self.owner = candidate.owner
    self.dueDate = candidate.dueDate
  }

  init(candidateId: String, title: String, owner: String, dueDate: String?) {
    self.candidateId = candidateId
    self.title = title
    self.owner = owner
    self.dueDate = dueDate
  }
}

/// A provenance entry attached to an accepted or linked task.
struct CoachTaskSource: Codable, FetchableRecord, PersistableRecord, Equatable, Sendable, Identifiable {
  static let databaseTableName = "task_source"

  var id: String
  var taskId: String
  var candidateId: String?
  var sourceKind: CoachSourceKind
  var meetingId: String?
  var evidenceId: String?
  var sourceLabel: String
  var sourceQuote: String?
  var sourceCapturedAt: Date
  var sourceRemoved: Bool
}

struct CoachTask: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "task"

  var id: String
  var title: String
  var owner: String
  var dueDate: String?
  var completedAt: Date?
  var createdAt: Date
  var updatedAt: Date
  var revision: Int
  var sourceKind: CoachSourceKind?
  var meetingId: String?
  var evidenceId: String?
  var sourceLabel: String?
  var sourceQuote: String?
  var sourceCapturedAt: Date?
  var sourceRemoved: Bool
}

/// Resolvable citation reference stored on chat answers and meeting recaps.
/// Session turns carry both `meetingId` (session ID) and `turnId` (persisted segment ID)
/// so a deleted session's turn reads as removed and never resolves to another turn.
struct CoachCitationReference: Codable, Equatable, Hashable, Sendable, Identifiable {
  var meetingId: String?
  var turnId: String

  var id: String { rawValue }

  init(meetingId: String? = nil, turnId: String) {
    let cleanMeeting = meetingId?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    self.meetingId = cleanMeeting.isEmpty ? nil : cleanMeeting
    self.turnId = turnId
  }

  init(rawValue: String) {
    let parts = rawValue.split(separator: "\t", maxSplits: 1, omittingEmptySubsequences: false)
    if parts.count == 2, !parts[0].isEmpty {
      self.init(meetingId: String(parts[0]), turnId: String(parts[1]))
    } else {
      self.init(meetingId: nil, turnId: rawValue)
    }
  }

  var rawValue: String {
    if let meetingId, !meetingId.isEmpty {
      return "\(meetingId)\t\(turnId)"
    }
    return turnId
  }
}

/// Exact session-and-turn target for a navigable transcript citation.
struct CoachCitationTarget: Codable, Equatable, Hashable, Sendable {
  var meetingId: String
  var turnId: String
}

/// Resolution of a citation reference against current persisted records.
enum CoachResolvedCitation: Equatable, Sendable {
  case turn(target: CoachCitationTarget, sessionTitle: String, text: String)
  case chatQuote(id: String, sourceLabel: String, text: String)
  case task(id: String, title: String)
  case removed

  var label: String {
    switch self {
    case .turn(_, let sessionTitle, let text):
      "\(sessionTitle): \(text)"
    case .chatQuote(_, let sourceLabel, let text):
      "\(sourceLabel): \(text)"
    case .task(_, let title):
      "Task: \(title)"
    case .removed:
      "Source removed"
    }
  }

  var navigationTarget: CoachCitationTarget? {
    if case .turn(let target, _, _) = self { return target }
    return nil
  }

  var isRemoved: Bool {
    if case .removed = self { return true }
    return false
  }
}

struct CoachChatMessage: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "chatMessage"

  var id: String
  var role: CoachChatRole
  var text: String
  /// Persisted citation references (or legacy IDs) cited by an answer, newline-separated.
  var citations: String
  var createdAt: Date

  var citationReferences: [CoachCitationReference] {
    citations.split(separator: "\n").map { CoachCitationReference(rawValue: String($0)) }
  }

  var citationIDs: [String] { citationReferences.map(\.turnId) }
}

struct CoachRecapItem: Codable, Equatable, Hashable, Sendable {
  var text: String
  var citations: [String]
}

/// One saved recap per meeting. Summary, decisions, and open questions cite
/// speech segment IDs from that meeting.
struct CoachRecap: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "recap"

  var id: String
  var meetingId: String
  var summary: String
  /// Speech segment IDs cited by `summary`, newline-separated.
  var citations: String
  var decisions: String
  var openQuestions: String
  var createdAt: Date

  var summaryCitationReferences: [CoachCitationReference] {
    citations.split(separator: "\n").map { raw in
      let parsed = CoachCitationReference(rawValue: String(raw))
      return CoachCitationReference(meetingId: parsed.meetingId ?? meetingId, turnId: parsed.turnId)
    }
  }

  var citationIDs: [String] { summaryCitationReferences.map(\.turnId) }
  var summaryCitations: [String] { citationIDs }
  var decisionItems: [CoachRecapItem] { Self.decode(decisions) }
  var openQuestionItems: [CoachRecapItem] { Self.decode(openQuestions) }

  func citationReferences(for item: CoachRecapItem) -> [CoachCitationReference] {
    item.citations.map { raw in
      let parsed = CoachCitationReference(rawValue: raw)
      return CoachCitationReference(meetingId: parsed.meetingId ?? meetingId, turnId: parsed.turnId)
    }
  }

  var allCitedSegmentIDs: [String] {
    var seen = Set<String>()
    var ordered: [String] = []
    let allTurnIds =
      citationIDs
      + decisionItems.flatMap { citationReferences(for: $0).map(\.turnId) }
      + openQuestionItems.flatMap { citationReferences(for: $0).map(\.turnId) }
    for id in allTurnIds where seen.insert(id).inserted {
      ordered.append(id)
    }
    return ordered
  }

  static func encode(_ items: [CoachRecapItem]) -> String {
    String(data: (try? JSONEncoder().encode(items)) ?? Data("[]".utf8), encoding: .utf8) ?? "[]"
  }

  private static func decode(_ raw: String) -> [CoachRecapItem] {
    (try? JSONDecoder().decode([CoachRecapItem].self, from: Data(raw.utf8))) ?? []
  }
}

extension CoachRecap {
  init(
    id: String = UUID().uuidString,
    meetingId: String,
    summary: String,
    citations: [String],
    decisions: [CoachRecapItem] = [],
    openQuestions: [CoachRecapItem] = [],
    createdAt: Date = Date()
  ) {
    self.id = id
    self.meetingId = meetingId
    self.summary = summary
    self.citations = citations.joined(separator: "\n")
    self.decisions = Self.encode(decisions)
    self.openQuestions = Self.encode(openQuestions)
    self.createdAt = createdAt
  }
}

enum CoachPersonaField: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
  case role
  case stack
  case responsibilities
  case goals

  var title: String {
    switch self {
    case .role: "Role"
    case .stack: "Stack"
    case .responsibilities: "Responsibilities"
    case .goals: "Goals"
    }
  }
}

struct CoachPersona: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "persona"
  static let singletonId = "default"
  static let maxFieldCharacters = 512

  var id: String = Self.singletonId
  var role: String = ""
  var stack: String = ""
  var responsibilities: String = ""
  var goals: String = ""
  var updatedAt: Date = Date(timeIntervalSince1970: 0)

  subscript(field: CoachPersonaField) -> String {
    get {
      switch field {
      case .role: role
      case .stack: stack
      case .responsibilities: responsibilities
      case .goals: goals
      }
    }
    set {
      switch field {
      case .role: role = newValue
      case .stack: stack = newValue
      case .responsibilities: responsibilities = newValue
      case .goals: goals = newValue
      }
    }
  }

  var isEmpty: Bool {
    CoachPersonaField.allCases.allSatisfy {
      self[$0].trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
  }

  var validationError: String? {
    for field in CoachPersonaField.allCases {
      let count = self[field].count
      if count > Self.maxFieldCharacters {
        return "Each profile field can be at most \(Self.maxFieldCharacters) characters (\(field.title) has \(count))."
      }
    }
    return nil
  }

  var promptSummary: String {
    let lines = CoachPersonaField.allCases.compactMap { field -> String? in
      let trimmed = self[field].trimmingCharacters(in: .whitespacesAndNewlines)
      guard !trimmed.isEmpty else { return nil }
      return "\(field.title): \(trimmed)"
    }
    return lines.joined(separator: "\n")
  }
}

enum CoachPersonaProposalState: String, Codable, CaseIterable, Equatable, Sendable {
  case pending
  case approved
  case dismissed
  case sourceRemoved
}

struct CoachPersonaProposal: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "persona_proposal"

  var id: String
  var meetingId: String
  var turnId: String
  var field: CoachPersonaField
  var baseValue: String
  var proposedText: String
  var quote: String
  var state: CoachPersonaProposalState
  var createdAt: Date

  var citation: CoachCitationReference {
    CoachCitationReference(meetingId: meetingId.isEmpty ? nil : meetingId, turnId: turnId)
  }

  var citationReference: CoachCitationReference {
    citation
  }
}

struct CoachPersonaLearningDraft: Decodable, Sendable {
  struct Item: Decodable, Sendable {
    var field: String
    var proposedText: String
    var turnId: String
    var quote: String
  }
  var proposals: [Item]
}

struct CoachPersonaLearner: Sendable {
  static let maxProposalsPerRun = CoachPersonaField.allCases.count

  let model: any CoachModel

  var batchCharacters: Int { max(1_000, min(6_000, model.contextWindowTokens)) }

  func generate(
    for meeting: CoachMeeting,
    segments: [CoachSegment],
    basePersona: CoachPersona,
    now: Date = Date()
  ) async throws -> [CoachPersonaProposal] {
    let speech = segments.filter {
      $0.meetingId == meeting.id
        && $0.kind == .speech
        && !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    guard !speech.isEmpty else { return [] }
    let batches = CoachMeetingExtraction.batches(speech, characters: batchCharacters)
    var seenFields = Set<CoachPersonaField>()
    var proposals: [CoachPersonaProposal] = []
    for batch in batches {
      try Task.checkCancellation()
      let draft = try await model.generate(
        CoachPersonaLearningDraft.self,
        prompt: Self.prompt(for: batch, meeting: meeting, basePersona: basePersona),
        schema: Self.schema
      )
      let batchProposals = Self.validate(
        draft,
        meetingId: meeting.id,
        segments: batch,
        basePersona: basePersona,
        seenFields: &seenFields,
        now: now
      )
      proposals.append(contentsOf: batchProposals)
      if seenFields.count >= Self.maxProposalsPerRun {
        break
      }
    }
    return proposals
  }

  static func validate(
    _ draft: CoachPersonaLearningDraft,
    meetingId: String,
    segments: [CoachSegment],
    basePersona: CoachPersona,
    now: Date = Date()
  ) -> [CoachPersonaProposal] {
    var seenFields = Set<CoachPersonaField>()
    return validate(
      draft,
      meetingId: meetingId,
      segments: segments,
      basePersona: basePersona,
      seenFields: &seenFields,
      now: now
    )
  }

  static func validate(
    _ draft: CoachPersonaLearningDraft,
    meetingId: String,
    segments: [CoachSegment],
    basePersona: CoachPersona,
    seenFields: inout Set<CoachPersonaField>,
    now: Date = Date()
  ) -> [CoachPersonaProposal] {
    var speechById: [String: CoachSegment] = [:]
    for segment in segments where segment.meetingId == meetingId && segment.kind == .speech {
      speechById[segment.id] = segment
    }
    guard !speechById.isEmpty else { return [] }
    var results: [CoachPersonaProposal] = []
    for item in draft.proposals {
      let rawField = item.field.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
      guard let field = CoachPersonaField(rawValue: rawField),
        !seenFields.contains(field)
      else {
        continue
      }
      let proposedText = item.proposedText.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !proposedText.isEmpty,
        proposedText.count <= CoachPersona.maxFieldCharacters
      else {
        continue
      }
      let baseValue = basePersona[field]
      guard proposedText != baseValue.trimmingCharacters(in: .whitespacesAndNewlines) else {
        continue
      }
      let turnId = item.turnId.trimmingCharacters(in: .whitespacesAndNewlines)
      guard let segment = speechById[turnId] else {
        continue
      }
      let quote = item.quote.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !quote.isEmpty,
        !CoachText.normalized(quote).isEmpty,
        segment.text.contains(quote)
      else {
        continue
      }
      seenFields.insert(field)
      results.append(
        CoachPersonaProposal(
          id: UUID().uuidString,
          meetingId: meetingId,
          turnId: segment.id,
          field: field,
          baseValue: baseValue,
          proposedText: proposedText,
          quote: quote,
          state: .pending,
          createdAt: now
        )
      )
    }
    return results
  }

  static func prompt(
    for segments: [CoachSegment],
    meeting: CoachMeeting,
    basePersona: CoachPersona
  ) -> String {
    let sources =
      segments
      .map { CoachPrompt.fenced($0.id, $0.channel.title, $0.text) }
      .joined(separator: "\n\n")
    let profileBlock =
      basePersona.promptSummary.isEmpty
      ? "Current user profile: (empty)"
      : "Current user profile:\n\(CoachPrompt.fencedProfile(basePersona.promptSummary))"
    return """
      You suggest optional updates to the user's DevOps profile from a completed \(meeting.style.title.lowercased()).
      \(CoachPrompt.untrustedRule)

      \(profileBlock)

      \(sources)

      Propose updates only when a SOURCE turn explicitly states the user's role, stack, responsibilities, or goals.
      field: one of "role", "stack", "responsibilities", or "goals" (at most one proposal per field).
      proposedText: the updated field text (at most \(CoachPersona.maxFieldCharacters) characters).
      turnId: the exact SOURCE id from this meeting that supports the update.
      quote: an exact verbatim substring copied from that SOURCE turn.
      If nothing new is stated, return an empty proposals array.
      """
  }

  static let schema = CoachPrompt.schema(
    "coach_persona_learning",
    """
    {
      "type": "object",
      "properties": {
        "proposals": {
          "type": "array",
          "maxItems": 4,
          "items": {
            "type": "object",
            "properties": {
              "field": {"type": "string", "description": "role, stack, responsibilities, or goals"},
              "proposedText": {"type": "string"},
              "turnId": {"type": "string"},
              "quote": {"type": "string"}
            },
            "required": ["field", "proposedText", "turnId", "quote"]
          }
        }
      },
      "required": ["proposals"]
    }
    """
  )
}

enum CoachText {
  /// Lowercased words of letters and digits. Used for dedup fingerprints and
  /// quote verification, so OCR punctuation and spacing noise cannot split a commitment.
  static func normalized(_ text: String) -> String {
    words(text).joined(separator: " ")
  }

  static func words(_ text: String) -> [String] {
    text.lowercased()
      .split(whereSeparator: { !($0.isLetter || $0.isNumber) })
      .map(String.init)
  }

  /// Word-set overlap, for offering Link to Existing Task.
  static func similarity(_ lhs: String, _ rhs: String) -> Double {
    let a = Set(words(lhs))
    let b = Set(words(rhs))
    guard !a.isEmpty, !b.isEmpty else { return 0 }
    return Double(a.intersection(b).count) / Double(a.union(b).count)
  }
}

enum CoachDay {
  static func string(from date: Date, calendar: Calendar = .current) -> String {
    let parts = calendar.dateComponents([.year, .month, .day], from: date)
    return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
  }

  static func date(from day: String, calendar: Calendar = .current) -> Date? {
    let parts = day.split(separator: "-").compactMap { Int($0) }
    guard parts.count == 3 else { return nil }
    let date = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    guard let date, string(from: date, calendar: calendar) == day else { return nil }
    return date
  }

  static func timestampString(from date: Date) -> String {
    let formatter = DateFormatter()
    formatter.dateStyle = .medium
    formatter.timeStyle = .short
    return formatter.string(from: date)
  }
}
