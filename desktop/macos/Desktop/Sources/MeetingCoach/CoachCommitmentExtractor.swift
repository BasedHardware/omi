import Foundation

// Owns task proposals from meetings and chat windows, produced by the on-device model.
// A proposal survives only if its quote appears verbatim in the evidence it cites.

struct CoachEvidence: Equatable, Sendable {
  let id: String
  let label: String
  let text: String
}

struct CoachCommitmentDraft: Decodable, Sendable {
  struct Item: Decodable, Sendable {
    var evidenceId: String
    var quote: String
    var title: String
    var owner: String
    var dueDate: String
  }
  var items: [Item]
}

/// Finds explicit commitments in captured text. The model proposes; validation keeps
/// only items whose quote is really in the cited source and whose date is a real day,
/// so a hallucinated task or a commitment from outside the source cannot reach review.
struct CoachCommitmentExtractor: Sendable {
  static let maxItemsPerBatch = 5

  let model: any CoachModel
  var calendar: Calendar = .current

  func extract(from evidence: [CoachEvidence], now: Date) async throws -> [CoachProposal] {
    guard !evidence.isEmpty else { return [] }
    let draft = try await model.generate(
      CoachCommitmentDraft.self, prompt: prompt(evidence, now: now), schema: Self.schema)
    return Self.validate(draft, evidence: evidence, calendar: calendar)
  }

  static func validate(_ draft: CoachCommitmentDraft, evidence: [CoachEvidence], calendar: Calendar)
    -> [CoachProposal]
  {
    let byId = Dictionary(lastWriteWins: evidence.map { ($0.id, $0) })
    var seen = Set<String>()
    var proposals: [CoachProposal] = []
    for item in draft.items.prefix(maxItemsPerBatch) {
      guard let source = byId[item.evidenceId] else { continue }
      let quote = item.quote.trimmingCharacters(in: .whitespacesAndNewlines)
      let fingerprint = CoachText.normalized(quote)
      guard !fingerprint.isEmpty, CoachText.normalized(source.text).contains(fingerprint) else { continue }
      let title = item.title.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !title.isEmpty, seen.insert(fingerprint).inserted else { continue }
      let rawDate = item.dueDate.trimmingCharacters(in: .whitespacesAndNewlines)
      let dueDate = CoachDay.date(from: rawDate, calendar: calendar) == nil ? nil : rawDate
      proposals.append(
        CoachProposal(
          evidenceId: source.id, quote: quote, title: title,
          owner: item.owner.trimmingCharacters(in: .whitespacesAndNewlines), dueDate: dueDate))
    }
    return proposals
  }

  private func prompt(_ evidence: [CoachEvidence], now: Date) -> String {
    let sources = evidence.map { CoachPrompt.fenced($0.id, $0.label, $0.text) }.joined(separator: "\n")
    return """
      You find explicit commitments: someone agreeing or being asked to do a specific thing.
      \(CoachPrompt.untrustedRule)
      \(CoachPrompt.todayLine(now, calendar: calendar))

      \(sources)

      For each commitment return evidenceId (the SOURCE id), quote (exact words copied from that source), \
      title (a short imperative task), owner (who will do it, "me" for the user, or "" if unclear), \
      and dueDate as YYYY-MM-DD resolved from today, or "" if no deadline was stated.
      Ignore greetings, opinions, past events, and vague intentions. Return no items if there are none.
      """
  }

  static let schema = CoachPrompt.schema(
    "coach_commitments",
    """
    {
      "type": "object",
      "properties": {
        "items": {
          "type": "array",
          "maxItems": \(maxItemsPerBatch),
          "items": {
            "type": "object",
            "properties": {
              "evidenceId": {"type": "string"},
              "quote": {"type": "string"},
              "title": {"type": "string"},
              "owner": {"type": "string"},
              "dueDate": {"type": "string"}
            },
            "required": ["evidenceId", "quote", "title", "owner", "dueDate"]
          }
        }
      },
      "required": ["items"]
    }
    """)
}

/// Batches an ended meeting's transcript through the extractor, committing each batch
/// with its cursor so a crash or failure resumes where it stopped.
struct CoachMeetingExtraction: Sendable {
  let store: CoachStore
  let extractor: CoachCommitmentExtractor

  /// Characters per batch, a fraction of the model's window so the prompt and answer fit.
  var batchCharacters: Int { max(1_000, min(6_000, extractor.model.contextWindowTokens)) }

  func run(meetingId: String, now: Date = Date()) async -> CoachExtractionState {
    do {
      guard let meeting = try store.meeting(id: meetingId) else { return .failed }
      let pending = try store.segments(meetingId: meetingId).filter {
        $0.seq >= meeting.extractionCursor && $0.kind == .speech
      }
      for batch in Self.batches(pending, characters: batchCharacters) {
        let evidence = batch.map { CoachEvidence(id: $0.id, label: $0.channel.title, text: $0.text) }
        let proposals = try await extractor.extract(from: evidence, now: now)
        try Task.checkCancellation()
        _ = try store.commitMeetingBatch(meetingId: meetingId, cursor: (batch.last?.seq ?? 0) + 1, proposals: proposals)
      }
      try store.setExtraction(meetingId: meetingId, state: .processed)
      return .processed
    } catch {
      try? store.setExtraction(meetingId: meetingId, state: .failed)
      return .failed
    }
  }

  static func batches(_ segments: [CoachSegment], characters: Int) -> [[CoachSegment]] {
    var batches: [[CoachSegment]] = []
    var current: [CoachSegment] = []
    var size = 0
    for segment in segments {
      if !current.isEmpty, size + segment.text.count > characters {
        batches.append(current)
        current = []
        size = 0
      }
      current.append(segment)
      size += segment.text.count
    }
    if !current.isEmpty { batches.append(current) }
    return batches
  }
}
