import Foundation

// Owns live coaching cards for the private coach: asks the on-device model about recent turns.
// A card is shown only when it cites turns the model saw, with a cooldown between cards.

enum CoachCardKind: String, Sendable {
  case reply
  case question
}

struct CoachCard: Identifiable, Equatable, Sendable {
  let id: String
  let kind: CoachCardKind
  let text: String
  let sourceIds: [String]
  let createdAt: Date
}

struct CoachCardDraft: Decodable, Sendable {
  var kind: String
  var text: String
  var sourceIds: [String]
}

/// Turns committed transcript into at most one suggestion at a time. The model sees
/// only the latest six turns, a card must cite turns it was shown, and nothing from a
/// stopped or paused session can surface after the fact.
@MainActor
final class CoachCardEngine {
  nonisolated static let turnWindow = 6
  nonisolated static let cooldown: TimeInterval = 20
  nonisolated static let maxCardCharacters = 280

  private let model: any CoachModel
  private let style: CoachSessionStyle
  private let goal: String
  private let examples: String
  private let persona: String
  private let now: () -> Date
  private let onCard: @MainActor (CoachCard) -> Void

  var onFailure: (@MainActor (Error) -> Void)?
  private(set) var turns: [CoachSegment] = []
  private(set) var isRequesting = false
  private(set) var lastFailure: Error?
  private var lastCardAt: Date?
  private var generation = 0
  private var pendingTurn = false

  init(
    model: any CoachModel, style: CoachSessionStyle, goal: String, examples: String,
    persona: String = "",
    now: @escaping () -> Date = Date.init, onCard: @escaping @MainActor (CoachCard) -> Void
  ) {
    self.model = model
    self.style = style
    self.goal = goal
    self.examples = examples
    self.persona = persona.trimmingCharacters(in: .whitespacesAndNewlines)
    self.now = now
    self.onCard = onCard
  }

  /// Returns the request task, if one started, so callers (and tests) can await it.
  @discardableResult
  func ingest(_ segment: CoachSegment) -> Task<Void, Never>? {
    guard segment.kind == .speech else { return nil }
    turns.append(segment)
    if turns.count > Self.turnWindow { turns.removeFirst(turns.count - Self.turnWindow) }
    pendingTurn = true
    return evaluate()
  }

  /// Fences every in-flight request: its answer is dropped on arrival.
  func halt() {
    generation += 1
    pendingTurn = false
  }

  /// Pause or stop ends suggestions; resume starts a fresh window.
  func resume() {
    generation += 1
    turns = []
  }

  private func evaluate() -> Task<Void, Never>? {
    guard pendingTurn, !isRequesting else { return nil }
    if let lastCardAt, now().timeIntervalSince(lastCardAt) < Self.cooldown { return nil }
    pendingTurn = false
    isRequesting = true
    let fence = generation
    let shown = turns
    let prompt = prompt(for: shown)
    let model = model
    return Task { [weak self] in
      let result: Result<CoachCardDraft, Error>
      do {
        result = .success(try await model.generate(CoachCardDraft.self, prompt: prompt, schema: Self.schema))
      } catch {
        result = .failure(error)
      }
      self?.finish(result, fence: fence, shown: shown)
    }
  }

  private func finish(_ result: Result<CoachCardDraft, Error>, fence: Int, shown: [CoachSegment]) {
    isRequesting = false
    guard fence == generation else { return }
    switch result {
    case .failure(let error):
      lastFailure = error
      onFailure?(error)
    case .success(let draft):
      lastFailure = nil
      if let card = Self.validate(draft, shown: shown, at: now()) {
        lastCardAt = card.createdAt
        onCard(card)
      }
    }
    // A turn that arrived during the request gets its own evaluation.
    _ = evaluate()
  }

  nonisolated static func validate(_ draft: CoachCardDraft, shown: [CoachSegment], at date: Date) -> CoachCard? {
    guard let kind = CoachCardKind(rawValue: draft.kind.lowercased()) else { return nil }
    let text = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !text.isEmpty, text.count <= maxCardCharacters else { return nil }
    let allowed = Set(shown.map(\.id))
    let cited = draft.sourceIds.filter { allowed.contains($0) }
    guard !cited.isEmpty, cited.count == draft.sourceIds.count else { return nil }
    return CoachCard(id: UUID().uuidString, kind: kind, text: text, sourceIds: cited, createdAt: date)
  }

  func prompt(for shown: [CoachSegment]) -> String {
    let role =
      switch style {
      case .meeting: "You help the user participate well in a live meeting."
      case .interview: "You help the user answer well in a live interview."
      }
    let sources = shown.map { CoachPrompt.fenced($0.id, $0.channel.title, $0.text) }.joined(separator: "\n")
    let profileBlock =
      persona.isEmpty
      ? ""
      : """

      User profile context (background context only, never a citable source):
      \(CoachPrompt.fencedProfile(persona))
      """
    return """
      \(role)
      \(CoachPrompt.untrustedRule)
      The user's goal: \(goal.isEmpty ? "not given" : goal)
      Examples of what good help looks like: \(examples.isEmpty ? "not given" : examples)\(profileBlock)
      Microphone is the user. System audio is whatever the Mac plays, usually the other people.

      Latest turns, oldest first:
      \(sources)

      Decide if the user needs help right now.
      kind "none": nothing useful to add. kind "reply": a short thing the user could say. \
      kind "question": a short question the user could ask.
      text: at most two sentences. sourceIds: the SOURCE ids that justify the card.
      """
  }

  static let schema = CoachPrompt.schema(
    "coach_card",
    """
    {
      "type": "object",
      "properties": {
        "kind": {"type": "string", "description": "none, reply, or question"},
        "text": {"type": "string"},
        "sourceIds": {"type": "array", "maxItems": 3, "items": {"type": "string"}}
      },
      "required": ["kind", "text", "sourceIds"]
    }
    """)
}
