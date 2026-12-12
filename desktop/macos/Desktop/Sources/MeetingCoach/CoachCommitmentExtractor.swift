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
    var duplicateOfId: String? = nil
  }
  var items: [Item]
}

/// Finds explicit commitments in captured text. The model proposes; validation keeps
/// only items whose quote is really in the cited source and whose date is a real day,
/// so a hallucinated task or a commitment from outside the source cannot reach review.
struct CoachCommitmentExtractor: Sendable {
  static let maxItemsPerBatch = 5

  let model: any CoachModel
  var persona: String = ""
  var calendar: Calendar = .current

  func extract(
    from evidence: [CoachEvidence], priorCandidates: [CoachPriorCandidate] = [], now: Date
  ) async throws -> [CoachProposal] {
    guard !evidence.isEmpty else { return [] }
    let draft = try await model.generate(
      CoachCommitmentDraft.self, prompt: prompt(evidence: evidence, priorCandidates: priorCandidates, now: now),
      schema: Self.schema)
    return Self.validate(
      draft, evidence: evidence, priorCandidates: priorCandidates, persona: persona, calendar: calendar, now: now)
  }

  static func validate(
    _ draft: CoachCommitmentDraft, against evidence: [CoachEvidence],
    priorCandidates: [CoachPriorCandidate] = [], persona: String = "",
    now: Date, calendar: Calendar = .current
  ) -> [CoachProposal] {
    validate(
      draft, evidence: evidence, priorCandidates: priorCandidates, persona: persona, calendar: calendar, now: now)
  }

  static func validate(
    _ draft: CoachCommitmentDraft, evidence: [CoachEvidence],
    priorCandidates: [CoachPriorCandidate] = [], persona: String = "",
    calendar: Calendar, now: Date
  ) -> [CoachProposal] {
    let byId = Dictionary(lastWriteWins: evidence.map { ($0.id, $0) })
    let knownPriorIds = Set(priorCandidates.map(\.id))
    let trimmedPersona = persona.trimmingCharacters(in: .whitespacesAndNewlines)
    let normalizedPersona = CoachText.normalized(trimmedPersona)
    var seen = Set<String>()
    var proposals: [CoachProposal] = []
    for item in draft.items.prefix(maxItemsPerBatch) {
      guard let source = byId[item.evidenceId] else { continue }
      let quote = item.quote.trimmingCharacters(in: .whitespacesAndNewlines)
      let fingerprint = CoachText.normalized(quote)
      let normalizedSource = CoachText.normalized(source.text)
      guard !fingerprint.isEmpty, normalizedSource.contains(fingerprint) else { continue }
      let title = item.title.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !title.isEmpty, seen.insert(fingerprint).inserted else { continue }
      let dueDate = deadline(in: source.text, quote: quote, proposed: item.dueDate, calendar: calendar, now: now)
      let rawDup = item.duplicateOfId?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
      let canonicalId = (!rawDup.isEmpty && knownPriorIds.contains(rawDup)) ? rawDup : nil
      let rawOwner = item.owner.trimmingCharacters(in: .whitespacesAndNewlines)
      let owner: String
      if !rawOwner.isEmpty, rawOwner.lowercased() != "me", !normalizedPersona.isEmpty {
        let normalizedOwner = CoachText.normalized(rawOwner)
        let inSource = !normalizedOwner.isEmpty && normalizedSource.contains(normalizedOwner)
        let inPersona = !normalizedOwner.isEmpty && normalizedPersona.contains(normalizedOwner)
        owner = (!inSource && inPersona) ? "" : rawOwner
      } else {
        owner = rawOwner
      }
      proposals.append(
        CoachProposal(
          evidenceId: source.id, quote: quote, title: title,
          owner: owner, dueDate: dueDate,
          canonicalCandidateId: canonicalId))
    }
    return proposals
  }

  private static func deadline(
    in text: String, quote: String, proposed: String, calendar: Calendar, now: Date
  ) -> String? {
    let sentences = text.components(separatedBy: CharacterSet(charactersIn: ".!?\n"))
    let matches = sentences.filter { CoachText.normalized($0).contains(CoachText.normalized(quote)) }
    guard matches.count == 1, let sentence = matches.first else { return nil }
    let words = CoachText.words(sentence)
    let today = calendar.startOfDay(for: now)
    let weekdays = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
    let mentioned = weekdays.enumerated().filter { words.contains($0.element) }
    if mentioned.count == 1, let weekday = mentioned.first {
      var offset = (weekday.offset + 1 - calendar.component(.weekday, from: today) + 7) % 7
      if let index = words.firstIndex(of: weekday.element), index > 0, words[index - 1] == "next" {
        offset = offset == 0 ? 7 : offset + 7
      }
      guard let day = calendar.date(byAdding: .day, value: offset, to: today) else { return nil }
      return CoachDay.string(from: day, calendar: calendar)
    }
    guard mentioned.isEmpty else { return nil }
    let relative = [("today", 0), ("tomorrow", 1)].filter { words.contains($0.0) }
    if relative.count == 1, let offset = relative.first?.1,
      let day = calendar.date(byAdding: .day, value: offset, to: today)
    {
      return CoachDay.string(from: day, calendar: calendar)
    }
    let raw = proposed.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let day = CoachDay.date(from: raw, calendar: calendar) else { return nil }
    if sentence.contains(raw) { return raw }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.calendar = calendar
    formatter.timeZone = calendar.timeZone
    for format in ["MMMM d", "MMM d", "d MMMM", "d MMM"] {
      formatter.dateFormat = format
      if CoachText.normalized(sentence).contains(CoachText.normalized(formatter.string(from: day))) {
        return raw
      }
    }
    return nil
  }

  func prompt(_ evidence: [CoachEvidence], priorCandidates: [CoachPriorCandidate] = [], now: Date) -> String {
    prompt(evidence: evidence, priorCandidates: priorCandidates, now: now)
  }

  func prompt(evidence: [CoachEvidence], priorCandidates: [CoachPriorCandidate] = [], now: Date) -> String {
    let sources = evidence.map { CoachPrompt.fenced($0.id, $0.label, $0.text) }.joined(separator: "\n")
    let trimmedPersona = persona.trimmingCharacters(in: .whitespacesAndNewlines)
    let profileBlock: String
    if trimmedPersona.isEmpty {
      profileBlock = ""
    } else {
      profileBlock = """

        User profile context (background context only, never a citable source or task owner unless stated in a SOURCE):
        \(CoachPrompt.fencedProfile(trimmedPersona))
        """
    }
    let priorBlock: String
    if priorCandidates.isEmpty {
      priorBlock = ""
    } else {
      let rows = priorCandidates.map { prior in
        CoachPrompt.fenced(
          prior.id, "PRIOR_\(prior.state.rawValue.uppercased())",
          "title: \(prior.title) | quote: \(prior.quote)")
      }.joined(separator: "\n")
      priorBlock = """

        Existing candidates in this room/session (pending, accepted, or dismissed):
        \(rows)
        """
    }
    return """
      You find explicit commitments: someone agreeing or being asked to do a specific thing.
      \(CoachPrompt.untrustedRule)
      \(CoachPrompt.todayLine(now, calendar: calendar))\(profileBlock)

      \(sources)\(priorBlock)

      For each commitment return evidenceId (the SOURCE id), quote (exact words copied from that source), \
      title (a short imperative task), owner (who will do it, "me" for the user, or "" if unclear), \
      dueDate as YYYY-MM-DD resolved from today (or "" if no deadline was stated), \
      and duplicateOfId set to the exact id of an existing candidate in this room/session if this commitment \
      means the same action as that pending, accepted, or dismissed candidate (or "" if it is new). \
      Still return the item with its duplicateOfId so the user can review the match.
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
              "dueDate": {"type": "string"},
              "duplicateOfId": {"type": "string"}
            },
            "required": ["evidenceId", "quote", "title", "owner", "dueDate", "duplicateOfId"]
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
    await runWithError(meetingId: meetingId, now: now).state
  }

  func runWithError(meetingId: String, now: Date = Date()) async -> (state: CoachExtractionState, error: Error?) {
    do {
      guard let meeting = try store.meeting(id: meetingId) else { return (.failed, CoachStoreError.notFound) }
      let pending = try store.segments(meetingId: meetingId).filter {
        $0.seq >= meeting.extractionCursor && $0.kind == .speech
      }
      for batch in Self.batches(pending, characters: batchCharacters) {
        let evidence = batch.map { CoachEvidence(id: $0.id, label: $0.channel.title, text: $0.text) }
        let priors = (try? store.priorCandidates(sourceKey: "meeting:\(meetingId)")) ?? []
        let proposals = try await extractor.extract(from: evidence, priorCandidates: priors, now: now)
        try Task.checkCancellation()
        _ = try store.commitMeetingBatch(meetingId: meetingId, cursor: (batch.last?.seq ?? 0) + 1, proposals: proposals)
      }
      try store.setExtraction(meetingId: meetingId, state: .processed)
      return (.processed, nil)
    } catch {
      try? store.setExtraction(meetingId: meetingId, state: .failed)
      return (.failed, error)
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
