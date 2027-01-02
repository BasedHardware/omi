import Foundation

/// Service for AI-powered goal features using direct Gemini calls
actor GoalsAIService {
  static let shared = GoalsAIService()

  private var geminiClient: GeminiClient?
  private var geminiClientInitAttempted = false

  struct NormalizedGoalInput {
    let title: String
    let goalType: GoalType
    let targetValue: Double
    let unit: String?
  }

  private let api: APIClient
  /// Test seam: answers the goal prompt instead of the model.
  private let goalAnswerForTesting: (@Sendable () async throws -> String)?

  init(api: APIClient = .shared, goalAnswerForTesting: (@Sendable () async throws -> String)? = nil) {
    self.api = api
    self.goalAnswerForTesting = goalAnswerForTesting
    // Don't eagerly initialize GeminiClient here — the API key may not
    // be available yet (fetched async by APIKeyService after app launch).
    // Instead, lazy-initialize on first use via getGeminiClient().
  }

  /// Lazy-initialize the GeminiClient on first use so the API key
  /// (set by APIKeyService.fetchKeys()) is available.
  private func getGeminiClient() -> GeminiClient? {
    if let client = geminiClient { return client }
    // If APIKeyService hasn't loaded yet, don't set the "attempted" flag — allow retry later
    guard APIKeyService.keysAvailable || !geminiClientInitAttempted else { return nil }
    geminiClientInitAttempted = true
    do {
      let client = try GeminiClient(model: ModelQoS.Gemini.lightweight, lane: .goals, workload: .interactive)
      geminiClient = client
      return client
    } catch {
      // If keys aren't loaded yet, reset flag so we retry once they are
      if !APIKeyService.keysAvailable {
        geminiClientInitAttempted = false
      }
      log("GoalsAIService: Failed to initialize GeminiClient: \(error)")
      return nil
    }
  }

  /// Response schema for normalizing ad-hoc onboarding goal text.
  private var onboardingGoalNormalizationSchema: GeminiRequest.GenerationConfig.ResponseSchema {
    GeminiRequest.GenerationConfig.ResponseSchema(
      type: "object",
      properties: [
        "title": .init(type: "string", description: "Concise goal title without filler words"),
        "goal_type": .init(type: "string", enum: ["boolean", "scale", "numeric"]),
        "target_value": .init(type: "number", description: "Numeric target value"),
        "unit": .init(type: "string", description: "Optional unit like users, sales, hours"),
      ],
      required: ["title", "goal_type", "target_value"]
    )
  }

  /// Normalize free-form onboarding goal input into structured goal fields.
  /// Example: "My goal is 200k users" -> title: "200k users", goalType: .numeric, targetValue: 200000, unit: "users"
  func normalizeOnboardingGoalInput(_ rawInput: String) async -> NormalizedGoalInput? {
    guard let client = getGeminiClient() else { return nil }

    struct Response: Codable {
      let title: String
      let goalType: String
      let targetValue: Double
      let unit: String?

      enum CodingKeys: String, CodingKey {
        case title, unit
        case goalType = "goal_type"
        case targetValue = "target_value"
      }
    }

    let prompt = """
      Normalize this onboarding goal input into clean structured fields.

      Input: "\(rawInput)"

      Rules:
      - Remove conversational filler like "my goal is", "i want to", "i need to".
      - Keep title short and noun/action focused.
      - If a numeric target is explicit (e.g., 200k, 10M), use goal_type=numeric and expand value (200k -> 200000).
      - If no explicit number, use goal_type=boolean and target_value=1.
      - Return JSON only.
      """

    do {
      let responseText = try await client.sendRequest(
        prompt: prompt,
        systemPrompt: "You clean and structure user goal text for product onboarding.",
        responseSchema: onboardingGoalNormalizationSchema
      )

      guard let data = responseText.data(using: .utf8) else { return nil }
      let parsed = try JSONDecoder().decode(Response.self, from: data)
      guard let type = GoalType(rawValue: parsed.goalType) else { return nil }
      let title = parsed.title.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !title.isEmpty else { return nil }

      return NormalizedGoalInput(
        title: title,
        goalType: type,
        targetValue: parsed.targetValue > 0 ? parsed.targetValue : 1,
        unit: parsed.unit?.trimmingCharacters(in: .whitespacesAndNewlines)
      )
    } catch {
      log("GoalsAI: normalizeOnboardingGoalInput failed: \(error.localizedDescription)")
      return nil
    }
  }

  /// Response schema for goal generation
  private var goalSuggestionSchema: GeminiRequest.GenerationConfig.ResponseSchema {
    GeminiRequest.GenerationConfig.ResponseSchema(
      type: "object",
      properties: [
        "suggested_title": .init(type: "string", description: "Brief, actionable goal title"),
        "suggested_description": .init(
          type: "string",
          description:
            "1-2 sentence description explaining why this goal matters and what success looks like"),
        "suggested_type": .init(
          type: "string", enum: ["boolean", "scale", "numeric"], description: "Type of goal"),
        "suggested_target": .init(type: "number", description: "Target value for the goal"),
        "suggested_min": .init(type: "number", description: "Minimum value"),
        "suggested_max": .init(type: "number", description: "Maximum value"),
        "reasoning": .init(type: "string", description: "Why this goal fits the user"),
        "linked_task_ids": .init(
          type: "array", description: "IDs of existing tasks relevant to this goal",
          items: .init(type: "string", properties: nil, required: nil)),
      ],
      required: [
        "suggested_title", "suggested_description", "suggested_type", "suggested_target",
        "suggested_min", "suggested_max", "reasoning",
      ]
    )
  }

  // MARK: - Rich Context Fetching

  /// Fetch rich user context for goal generation/suggestion
  private func fetchRichContext() async -> (
    memories: String, conversations: String, actionItems: String, persona: String,
    existingGoals: String, completedGoals: String, abandonedGoals: String,
    rawTasks: [TaskActionItem]
  ) {
    // Fetch all context in parallel — no truncation, full items
    async let memoriesFetch = { () async -> [ServerMemory] in
      do { return try await MemoryStorage.shared.onlyForModel(api.getMemories(limit: 500)) } catch {
        log("GoalsAI: Failed to fetch memories: \(error.localizedDescription)")
        return []
      }
    }()
    async let conversationsFetch = { () async -> [ServerConversation] in
      do {
        return try await api.getConversations(limit: 100, statuses: [.completed])
      } catch {
        log("GoalsAI: Failed to fetch conversations: \(error.localizedDescription)")
        return []
      }
    }()
    async let actionItemsFetch = { () async -> ActionItemsListResponse? in
      do { return try await api.getActionItems(limit: 100, completed: false) } catch {
        log("GoalsAI: Failed to fetch action items: \(error.localizedDescription)")
        return nil
      }
    }()
    async let personaFetch = { () async -> Persona? in
      do { return try await api.getPersona() } catch {
        log("GoalsAI: Failed to fetch persona: \(error.localizedDescription)")
        return nil
      }
    }()
    async let goalsFetch = { () async -> [OmiAPI.GoalResponse] in
      do { return try await api.getGoalsIncludingEnded() } catch {
        log("GoalsAI: Failed to fetch goals: \(error.localizedDescription)")
        return []
      }
    }()

    let (memories, conversations, actionItems, persona, allGoals) = await (
      memoriesFetch, conversationsFetch, actionItemsFetch, personaFetch, goalsFetch
    )

    let goals = allGoals.filter(\.isActive)
    let completed = allGoals.filter { $0.status == .achieved }
    let abandoned = allGoals.filter { $0.status == .abandoned }

    let tasks = actionItems?.items ?? []
    log(
      "GoalsAI: Fetched context — \(memories.count) memories, \(conversations.count) conversations, \(tasks.count) tasks, persona: \(persona != nil ? "yes" : "no"), \(goals.count) existing goals, \(completed.count) completed, \(abandoned.count) abandoned"
    )

    // Build context strings — full content, no truncation
    let memoryContext = memories.map { $0.content }.joined(separator: "\n")
    let conversationContext =
      conversations
      .compactMap { $0.structured.overview.isEmpty ? nil : $0.structured.overview }
      .joined(separator: "\n")
    // Include task IDs so the AI can reference them for linking
    let actionItemsContext = tasks.map { "[\($0.id)] \($0.description)" }.joined(separator: "\n")
    let personaContext: String
    if let p = persona {
      personaContext = "\(p.name): \(p.description)"
    } else {
      personaContext = "No persona set"
    }
    let existingGoalsContext =
      goals.isEmpty
      ? "None"
      : goals.map { "- \($0.title) (\(Int($0.currentValue))/\(Int($0.targetValue)))" }.joined(
        separator: "\n")
    let completedGoalsContext =
      completed.isEmpty
      ? "None"
      : completed.map { "- \($0.title) (achieved \(Int($0.currentValue))/\(Int($0.targetValue)))" }
        .joined(separator: "\n")
    let abandonedGoalsContext =
      abandoned.isEmpty
      ? "None"
      : abandoned.map {
        "- \($0.title) (stopped at \(Int($0.currentValue))/\(Int($0.targetValue)))"
      }.joined(separator: "\n")

    return (
      memoryContext, conversationContext, actionItemsContext, personaContext, existingGoalsContext,
      completedGoalsContext, abandonedGoalsContext, tasks
    )
  }

  // MARK: - Generate Goal (automatic)

  /// Automatically generate and create a goal based on rich user context, for the account it was read from
  func generateGoal() async throws -> Goal {
    guard let session = RecordingOwnerScope.session else { throw CancellationError() }
    return try await RecordingOwnerScope.$authorization.withValue(session) { try await createSuggestedGoal() }
  }

  private func createSuggestedGoal() async throws -> Goal {
    guard let client = getGeminiClient() else {
      throw GoalsAIError.clientNotInitialized
    }

    let ctx = await fetchRichContext()

    // Check if there's enough context to generate a meaningful goal
    if ctx.memories.isEmpty && ctx.conversations.isEmpty && ctx.actionItems.isEmpty {
      log("GoalsAI: Not enough context to generate a goal")
      throw GoalsAIError.insufficientContext
    }

    // Build prompt
    let prompt = GoalPrompts.generateGoal
      .replacingOccurrences(of: "{persona_context}", with: ctx.persona)
      .replacingOccurrences(
        of: "{memory_context}", with: ctx.memories.isEmpty ? "No memories yet" : ctx.memories
      )
      .replacingOccurrences(
        of: "{conversation_context}",
        with: ctx.conversations.isEmpty ? "No recent conversations" : ctx.conversations
      )
      .replacingOccurrences(
        of: "{action_items_context}",
        with: ctx.actionItems.isEmpty ? "No active tasks" : ctx.actionItems
      )
      .replacingOccurrences(of: "{existing_goals}", with: ctx.existingGoals)
      .replacingOccurrences(of: "{completed_goals}", with: ctx.completedGoals)
      .replacingOccurrences(of: "{abandoned_goals}", with: ctx.abandonedGoals)

    log("GoalsAI: Model: default (Flash)")
    log(
      "GoalsAI: Context sizes — memories: \(ctx.memories.count) chars, conversations: \(ctx.conversations.count) chars, tasks: \(ctx.actionItems.count) chars, persona: \(ctx.persona.count) chars, existing goals: \(ctx.existingGoals.count) chars, completed: \(ctx.completedGoals.count) chars, abandoned: \(ctx.abandonedGoals.count) chars"
    )

    // Call Gemini
    let responseText: String
    if let goalAnswerForTesting {
      responseText = try await goalAnswerForTesting()
    } else {
      responseText = try await client.sendRequest(
        prompt: prompt,
        systemPrompt:
          "You are a goal coach. Generate one meaningful, achievable goal based on the user's full context.",
        responseSchema: goalSuggestionSchema
      )
    }

    guard let data = responseText.data(using: .utf8) else {
      throw GoalsAIError.invalidResponse
    }

    let suggestion = try JSONDecoder().decode(GoalSuggestion.self, from: data)
    log(
      "GoalsAI: Generated goal suggestion, linked tasks: \(suggestion.linkedTaskIds?.count ?? 0)"
    )

    // Auto-create the goal via API
    let goal = try await api.createGoal(
      title: suggestion.suggestedTitle,
      description: suggestion.suggestedDescription,
      goalType: suggestion.goalType,
      targetValue: suggestion.suggestedTarget,
      currentValue: 0,
      minValue: suggestion.suggestedMin,
      maxValue: suggestion.suggestedMax,
      source: "ai_suggested"
    )

    // Sync to local storage
    try RecordingOwnerScope.requireAuthorization()
    _ = try? await GoalStorage.shared.syncServerGoal(goal)

    log("GoalsAI: Auto-created goal (id: \(goal.id))")

    // Link suggested tasks to the goal
    if let taskIds = suggestion.linkedTaskIds, !taskIds.isEmpty {
      // Validate task IDs against actual fetched tasks
      let validIds = Set(ctx.rawTasks.map { $0.id })
      let confirmedIds = taskIds.filter { validIds.contains($0) }
      log("GoalsAI: Linking \(confirmedIds.count) tasks to goal \(goal.id)")

      for taskId in confirmedIds {
        do {
          _ = try await api.updateActionItem(id: taskId, goalId: goal.id)
          log("GoalsAI: Linked task \(taskId) to goal \(goal.id)")
        } catch {
          log("GoalsAI: Failed to link task \(taskId): \(error.localizedDescription)")
        }
      }
    }

    return goal
  }

  // MARK: - Get Goal Advice

  /// Get AI-generated actionable insight for achieving a goal
  func getGoalInsight(goal: Goal) async throws -> String {
    guard let client = getGeminiClient() else {
      throw GoalsAIError.clientNotInitialized
    }

    // 1. Fetch context
    let memories = try await MemoryStorage.shared.onlyForModel(APIClient.shared.getMemories(limit: 15))
    let conversations = try await APIClient.shared.getConversations(
      limit: 10, statuses: [.completed])

    let memoryContext =
      memories
      .map { String($0.content.prefix(150)) }
      .joined(separator: "\n")

    let conversationContext =
      conversations
      .compactMap {
        $0.structured.overview.isEmpty ? nil : String($0.structured.overview.prefix(250))
      }
      .joined(separator: "\n")

    let progressPct =
      goal.targetValue > 0
      ? (goal.currentValue / goal.targetValue) * 100
      : 0

    // 2. Build prompt
    let prompt = GoalPrompts.goalAdvice
      .replacingOccurrences(of: "{goal_title}", with: goal.title)
      .replacingOccurrences(of: "{current_value}", with: String(format: "%.0f", goal.currentValue))
      .replacingOccurrences(of: "{target_value}", with: String(format: "%.0f", goal.targetValue))
      .replacingOccurrences(of: "{progress_pct}", with: String(format: "%.1f", progressPct))
      .replacingOccurrences(
        of: "{conversation_context}",
        with: conversationContext.isEmpty ? "No recent conversations" : conversationContext
      )
      .replacingOccurrences(
        of: "{memory_context}", with: memoryContext.isEmpty ? "No facts available" : memoryContext)

    // 3. Call Gemini (text response, no schema)
    let response = try await client.sendTextRequest(
      prompt: prompt,
      systemPrompt:
        "You are a strategic advisor. Give specific, actionable advice based on user context. Be concise."
    )

    return
      response
      .trimmingCharacters(in: .whitespacesAndNewlines)
      .trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
  }

  // MARK: - Extract Progress from All Goals

  /// Extract progress for all active goals from text (e.g., after chat or conversation)
  func extractProgressFromAllGoals(text: String) async {
    guard text.count >= 10 else { return }
    await RecordingOwnerScope.forCurrentSession { await extractProgressOfEachGoal(text: text) }
  }

  private func extractProgressOfEachGoal(text: String) async {
    do {
      let goals = try await APIClient.shared.getGoals()
      guard !goals.isEmpty else { return }

      log("GoalsAI: Checking \(goals.count) goals for progress")

      for goal in goals {
        do {
          if let result = try await extractProgress(text: text, goal: goal, updateIfFound: true),
            result.found, result.value != nil
          {
            log("GoalsAI: Found progress")
          }
        } catch {
          // Swallow per-goal errors to continue checking other goals
          log(
            "GoalsAI: Error extracting progress: \(type(of: error))")
        }
      }
    } catch {
      log("GoalsAI: Failed to fetch goals for progress extraction: \(error.localizedDescription)")
    }
  }

  // MARK: - Extract Progress

  /// Extract goal progress from text and optionally update via API
  func extractProgress(text: String, goal: Goal, updateIfFound: Bool = true) async throws
    -> ProgressExtraction?
  {
    guard let client = getGeminiClient() else {
      throw GoalsAIError.clientNotInitialized
    }

    guard text.count >= 5 else {
      return nil
    }

    // Build prompt
    let prompt = GoalPrompts.extractProgress
      .replacingOccurrences(of: "{goal_title}", with: goal.title)
      .replacingOccurrences(of: "{goal_type}", with: goal.goalType.rawValue)
      .replacingOccurrences(of: "{current_value}", with: String(format: "%.0f", goal.currentValue))
      .replacingOccurrences(of: "{target_value}", with: String(format: "%.0f", goal.targetValue))
      .replacingOccurrences(of: "{text}", with: String(text.prefix(500)))

    // Build response schema
    let responseSchema = GeminiRequest.GenerationConfig.ResponseSchema(
      type: "object",
      properties: [
        "found": .init(type: "boolean", description: "Whether progress was found"),
        "value": .init(type: "number", description: "The extracted progress value"),
        "reasoning": .init(type: "string", description: "Brief explanation"),
      ],
      required: ["found"]
    )

    // Call Gemini
    let responseText = try await client.sendRequest(
      prompt: prompt,
      systemPrompt:
        "Extract goal progress from text. Only return found=true if confident about the specific goal.",
      responseSchema: responseSchema
    )

    guard let data = responseText.data(using: .utf8) else {
      return nil
    }

    let result = try JSONDecoder().decode(ProgressExtraction.self, from: data)

    // Update via API if found and requested
    if updateIfFound, result.found, let value = result.value, value != goal.currentValue {
      log("GoalsAI: Updating progress")
      _ = try await APIClient.shared.updateGoalProgress(goalId: goal.id, currentValue: value)
    }

    return result
  }
}

// MARK: - Errors

enum GoalsAIError: LocalizedError {
  case clientNotInitialized
  case invalidResponse
  case insufficientContext

  var errorDescription: String? {
    switch self {
    case .clientNotInitialized:
      return "AI features are not configured. Please update the app."
    case .invalidResponse:
      return "AI service returned an unexpected response. Please try again."
    case .insufficientContext:
      return "Not enough user context to generate a meaningful goal"
    }
  }
}
