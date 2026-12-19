import Foundation

// Owns meeting recap generation for the private coach: one summary, decisions, and
// open questions per meeting, each citing speech turns from that meeting.
// Recaps never create tasks or commitment candidates.

struct CoachRecapDraft: Decodable, Sendable {
  struct Item: Decodable, Sendable {
    var text: String
    var citations: [String]
  }
  var summary: String
  var citations: [String]
  var decisions: [Item]
  var openQuestions: [Item]
}

struct CoachRecapGenerator: Sendable {
  static let maxCitations = 5
  static let maxItemsPerSection = 5

  let model: any CoachModel

  /// Characters per transcript batch, bounded to the model's context window so
  /// long meetings are summarized in full without silent truncation.
  var batchCharacters: Int { max(1_000, min(6_000, model.contextWindowTokens)) }

  func generate(
    for meeting: CoachMeeting,
    segments: [CoachSegment],
    now: Date = Date()
  ) async throws -> CoachRecap {
    let speech = segments.filter { $0.meetingId == meeting.id && $0.kind == .speech }
    guard !speech.isEmpty else {
      throw LocalInferenceError.invalidResponse("empty_transcript")
    }
    let batches = CoachMeetingExtraction.batches(speech, characters: batchCharacters)
    if batches.count == 1 {
      let draft = try await model.generate(
        CoachRecapDraft.self,
        prompt: prompt(for: batches[0], meeting: meeting),
        schema: Self.schema
      )
      guard let recap = Self.validate(draft, segments: batches[0], meetingId: meeting.id, at: now) else {
        throw LocalInferenceError.invalidResponse("invalid_recap")
      }
      return recap
    }

    var partials: [CoachRecap] = []
    partials.reserveCapacity(batches.count)
    for (index, batch) in batches.enumerated() {
      try Task.checkCancellation()
      let draft = try await model.generate(
        CoachRecapDraft.self,
        prompt: prompt(for: batch, meeting: meeting, partIndex: index + 1, partCount: batches.count),
        schema: Self.schema
      )
      guard let partial = Self.validate(draft, segments: batch, meetingId: meeting.id, at: now) else {
        throw LocalInferenceError.invalidResponse("invalid_recap")
      }
      partials.append(partial)
    }

    while partials.count > 1 {
      let groups = Self.partialGroups(partials, characters: batchCharacters)
      var nextPartials: [CoachRecap] = []
      nextPartials.reserveCapacity(groups.count)
      for group in groups {
        try Task.checkCancellation()
        if group.count == 1 {
          nextPartials.append(group[0])
          continue
        }
        let citedInGroup = Set(group.flatMap(\.allCitedSegmentIDs))
        let allowedSegments = speech.filter { citedInGroup.contains($0.id) }
        let draft = try await model.generate(
          CoachRecapDraft.self,
          prompt: reducePrompt(for: group, meeting: meeting),
          schema: Self.schema
        )
        guard let reduced = Self.validate(draft, segments: allowedSegments, meetingId: meeting.id, at: now) else {
          throw LocalInferenceError.invalidResponse("invalid_recap")
        }
        nextPartials.append(reduced)
      }
      partials = nextPartials
    }

    guard let finalRecap = partials.first else {
      throw LocalInferenceError.invalidResponse("invalid_recap")
    }
    return finalRecap
  }

  static func validate(
    _ draft: CoachRecapDraft,
    segments: [CoachSegment],
    meetingId: String,
    at date: Date = Date()
  ) -> CoachRecap? {
    let allowed = Set(
      segments
        .filter { $0.meetingId == meetingId && $0.kind == .speech }
        .map(\.id)
    )
    guard !allowed.isEmpty else { return nil }
    let summary = draft.summary.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !summary.isEmpty,
      let summaryCitations = validateCitations(draft.citations, allowed: allowed)
    else {
      return nil
    }

    var decisions: [CoachRecapItem] = []
    for item in draft.decisions.prefix(maxItemsPerSection) {
      let text = item.text.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !text.isEmpty,
        let citations = validateCitations(item.citations, allowed: allowed)
      else {
        return nil
      }
      decisions.append(CoachRecapItem(text: text, citations: citations))
    }

    var openQuestions: [CoachRecapItem] = []
    for item in draft.openQuestions.prefix(maxItemsPerSection) {
      let text = item.text.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !text.isEmpty,
        let citations = validateCitations(item.citations, allowed: allowed)
      else {
        return nil
      }
      openQuestions.append(CoachRecapItem(text: text, citations: citations))
    }

    return CoachRecap(
      id: UUID().uuidString,
      meetingId: meetingId,
      summary: summary,
      citations: summaryCitations,
      decisions: decisions,
      openQuestions: openQuestions,
      createdAt: date
    )
  }

  private static func validateCitations(_ raw: [String], allowed: Set<String>) -> [String]? {
    guard !raw.isEmpty else { return nil }
    var seen = Set<String>()
    var ordered: [String] = []
    for id in raw.prefix(maxCitations) {
      let trimmed = id.trimmingCharacters(in: .whitespacesAndNewlines)
      guard allowed.contains(trimmed) else { return nil }
      if seen.insert(trimmed).inserted {
        ordered.append(trimmed)
      }
    }
    if raw.count > maxCitations {
      for id in raw.dropFirst(maxCitations) {
        let trimmed = id.trimmingCharacters(in: .whitespacesAndNewlines)
        guard allowed.contains(trimmed) else { return nil }
      }
    }
    return ordered.isEmpty ? nil : ordered
  }

  static func partialGroups(_ partials: [CoachRecap], characters: Int) -> [[CoachRecap]] {
    guard partials.count > 1 else { return [partials] }
    var groups: [[CoachRecap]] = []
    var current: [CoachRecap] = []
    var size = 0
    for partial in partials {
      let cost = renderedPartial(partial, index: current.count + 1).count
      if current.count >= 2, size + cost > characters {
        groups.append(current)
        current = []
        size = 0
      }
      current.append(partial)
      size += cost
    }
    if current.count == 1, !groups.isEmpty {
      groups[groups.count - 1].append(current[0])
    } else if !current.isEmpty {
      groups.append(current)
    }
    return groups
  }

  private static func renderedPartial(_ partial: CoachRecap, index: Int) -> String {
    var lines: [String] = [
      "Part \(index) summary [citations: \(partial.citationIDs.joined(separator: ", "))]: \(partial.summary)"
    ]
    for decision in partial.decisionItems {
      lines.append(
        "Decision [citations: \(decision.citations.joined(separator: ", "))]: \(decision.text)")
    }
    for question in partial.openQuestionItems {
      lines.append(
        "Open question [citations: \(question.citations.joined(separator: ", "))]: \(question.text)")
    }
    return CoachPrompt.fenced(
      partial.citationIDs.joined(separator: ","),
      "PART_\(index)",
      lines.joined(separator: "\n")
    )
  }

  private func prompt(
    for segments: [CoachSegment],
    meeting: CoachMeeting,
    partIndex: Int? = nil,
    partCount: Int? = nil
  ) -> String {
    let sources = segments.map { CoachPrompt.fenced($0.id, $0.channel.title, $0.text) }.joined(separator: "\n")
    let heading: String
    if let partIndex, let partCount, partCount > 1 {
      heading = "Transcript part \(partIndex) of \(partCount), oldest first:"
    } else {
      heading = "Transcript turns, oldest first:"
    }
    return """
      You write a concise recap of a \(meeting.style.title.lowercased()) from its transcript.
      \(CoachPrompt.untrustedRule)
      Session title: \(meeting.title)
      The user's goal: \(meeting.goal.isEmpty ? "not given" : meeting.goal)

      \(heading)
      \(sources)

      Return:
      summary: a concise 1–3 sentence summary of what was discussed.
      citations: the SOURCE ids from above that support the summary (at least one).
      decisions: explicit decisions agreed on in these turns, each with text and citations (the SOURCE ids that state the decision). Return [] if no decisions were made.
      openQuestions: unresolved questions raised in these turns, each with text and citations (the SOURCE ids where the question was raised). Return [] if no open questions remain.
      Cite only SOURCE ids shown above. Never invent ids, and do not list action items or tasks as decisions.
      """
  }

  private func reducePrompt(for partials: [CoachRecap], meeting: CoachMeeting) -> String {
    let sections = partials.enumerated().map { index, partial in
      Self.renderedPartial(partial, index: index + 1)
    }.joined(separator: "\n")
    return """
      You combine partial recaps from one \(meeting.style.title.lowercased()) into a single meeting recap.
      \(CoachPrompt.untrustedRule)
      Session title: \(meeting.title)
      The user's goal: \(meeting.goal.isEmpty ? "not given" : meeting.goal)

      Partial recaps with their transcript SOURCE ids:
      \(sections)

      Produce one combined recap:
      summary: a concise 1–3 sentence overview of the whole session.
      citations: the transcript SOURCE ids (from the [citations: ...] lists above) that support the summary.
      decisions: explicit decisions made across the session, each with text and citations (transcript SOURCE ids). Return [] if none.
      openQuestions: unresolved questions from the session, each with text and citations (transcript SOURCE ids). Return [] if none.
      Every summary, decision, and open question must cite at least one valid transcript SOURCE id from above. Never create tasks or action items.
      """
  }

  static let schema = CoachPrompt.schema(
    "coach_recap",
    """
    {
      "type": "object",
      "properties": {
        "summary": {"type": "string"},
        "citations": {
          "type": "array",
          "maxItems": \(maxCitations),
          "items": {"type": "string"}
        },
        "decisions": {
          "type": "array",
          "maxItems": \(maxItemsPerSection),
          "items": {
            "type": "object",
            "properties": {
              "text": {"type": "string"},
              "citations": {
                "type": "array",
                "maxItems": \(maxCitations),
                "items": {"type": "string"}
              }
            },
            "required": ["text", "citations"]
          }
        },
        "openQuestions": {
          "type": "array",
          "maxItems": \(maxItemsPerSection),
          "items": {
            "type": "object",
            "properties": {
              "text": {"type": "string"},
              "citations": {
                "type": "array",
                "maxItems": \(maxCitations),
                "items": {"type": "string"}
              }
            },
            "required": ["text", "citations"]
          }
        }
      },
      "required": ["summary", "citations", "decisions", "openQuestions"]
    }
    """)
}
