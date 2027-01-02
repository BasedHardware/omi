import Foundation

extension ChatToolExecutor {
  struct MemoryCreationInput: Equatable {
    let content: String
  }

  /// Normalize and bound the only user-controlled value accepted by the
  /// explicit chat memory write. Tier, durability, tags, and other lifecycle
  /// fields deliberately do not belong to this tool's input contract.
  nonisolated static func memoryCreationInput(_ arguments: [String: Any]) -> MemoryCreationInput? {
    guard let rawContent = arguments["content"] as? String else { return nil }
    let content = rawContent.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !content.isEmpty, content.count <= 1000 else { return nil }
    return MemoryCreationInput(content: content)
  }

  /// Remember-commands outside English. Several of these languages have no word
  /// boundaries a regex can see, so each command is anchored to the start or the
  /// end of a sentence. Keep identical to external-surface-tool-policy.ts.
  private nonisolated static let foreignCommandPrefix = [
    #"recuerda|recuerde|recordá|acuérdate|no (?:te )?olvides|no (?:se )?olvide"#,
    #"lembra|lembre|lembra-te|lembre-se|não (?:se )?esqueça|não esquece"#,
    #"souviens-toi|souvenez-vous|rappelle-toi|retiens|retenez|n'oublie pas|n'oubliez pas"#,
    #"merke? dir|merken sie sich|denke? daran|vergiss nicht"#,
    #"ricorda|ricordati|non dimenticare|onthoud|vergeet niet"#,
    #"запомни|запомните|не забудь|не забудьте|запам'ятай|запам'ятайте"#,
    #"zapamiętaj|pamiętaj|nie zapomnij|hãy nhớ|ghi nhớ|nhớ rằng|nhớ là|đừng quên|ingat|ingatlah|jangan lupa|تذكر|لا تنس"#,
  ].joined(separator: "|")
  private nonisolated static let foreignCommandSuffix = [
    #"(?:覚えて|記憶して)(?:おいて)?(?:ください|下さい)?[ねよ]?|覚えといて[ねよ]?"#,
    #"기억해(?:\s*(?:줘|줘요|주세요|둬|두세요))?|잊지\s*마(?:세요)?|unutma|hatırla|याद रख(?:ना|ो|ें|िए)"#,
  ].joined(separator: "|")
  private nonisolated static let foreignPolite =
    #"(?:(?:por favor|s'il te plaît|s'il vous plaît|bitte|per favore|alsjeblieft|пожалуйста|будь ласка|proszę|tolong|من فضلك),?\s+)?"#
  private nonisolated static let chineseCommand = #"(?:请|請|帮我|幫我)*(?:记住|記住|记下|記下|别忘了|別忘了)"#
  private nonisolated static let foreignDeictic =
    #"esto|eso|isto|isso|ça|cela|das|questo|dit|это|це|to|điều này|ini|这个|這個|这件事|這件事|هذا"#
  private nonisolated static let foreignCommandPattern =
    #"(?:^|[.!;,。،、\n]\s*)(?:\#(foreignPolite)(?:\#(foreignCommandPrefix))(?=[\s,:]|$)|\#(chineseCommand))"#
    + #"|(?:\#(foreignCommandSuffix))[\s.!。]*$"#
  private nonisolated static let foreignAnaphoricOnlyPattern =
    #"^(?:\#(foreignPolite)(?:\#(foreignCommandPrefix))|\#(chineseCommand))[\s,:]*(?:\#(foreignDeictic))?[\s.!。]*$"#
    + #"|^(?:(?:これ|それ|이거|이것|그거|bunu|इसे|यह)[をは을를]?\s*)?(?:\#(foreignCommandSuffix))[\s.!。]*$"#

  /// "Remember (that) <fact>" opening the message; words inside the fact are not judged.
  private nonisolated static let leadingFactPattern =
    #"^(?:hey\s+)?(?:omi[,\s]+)?(?:please\s+)?remember\s+(?!(?:this|it|when|how|if|why|what|where|who)\b)(?!that\s*[,;:])[^.!?]+(?=[.!]|$)"#
  private nonisolated static let refusedSavePattern =
    #"\b(?:don't|do not|never|not to)\s+(?:\w+\s+)?(?:remember|save|store|keep)\s+(?:this|that|it)\b"#

  private nonisolated static func memoryCommandText(_ prompt: String) -> String {
    strippingRuntimeClockPreamble(prompt)
      .precomposedStringWithCompatibilityMapping
      .replacingOccurrences(of: "[‘’]", with: "'", options: .regularExpression)
      .lowercased()
      .trimmingCharacters(in: .whitespacesAndNewlines)
      .replacingOccurrences(
        of: #"\b(?:don't|do not|never) forget\b(?!\s+to\b)"#, with: "remember", options: .regularExpression)
  }

  /// Direct memory writes are limited to a typed main/floating desktop chat
  /// turn whose user text contains an affirmative save request. Runtime
  /// surfaces such as voice, task chat, onboarding, delegated work, and
  /// background runs fail closed because they cannot establish that intent.
  nonisolated static func isExplicitMemorySaveIntent(
    userText: String?,
    surfaceKind: String?
  ) -> Bool {
    guard let surfaceKind, ["main_chat", "floating_chat"].contains(surfaceKind) else { return false }
    guard let userText else { return false }
    let text = memoryCommandText(userText)
    guard !text.isEmpty else { return false }

    // Keep this validator in lockstep with hasExplicitMemorySaveIntent in
    // desktop/macos/agent/src/runtime/external-surface-tool-policy.ts:
    // negations, recall questions, and assistant-authored suggestions are not
    // authorization for a write. Shared cases live in
    // agent/tests/fixtures/memory-save-intent-corpus.json.
    let negativePattern =
      #"(?:\b(?:don't|do not|never|no longer|without|not to)\b[^.!?]{0,96}\b(?:remember|save|store|keep)\b|\b(?:remember|save|store|keep)\b[^.!?]{0,96}\b(?:not|never)\b)"#
    if let leadingFact = text.range(of: leadingFactPattern, options: .regularExpression),
      text.range(of: refusedSavePattern, options: .regularExpression) == nil,
      text[leadingFact.upperBound...].range(of: negativePattern, options: .regularExpression) == nil
    {
      return true
    }
    guard text.range(of: negativePattern, options: .regularExpression) == nil else { return false }
    if !text.contains("?"), text.range(of: foreignCommandPattern, options: .regularExpression) != nil { return true }

    if text.contains("?") {
      let politeCommand =
        text.range(
          of: #"\bplease\b[^.!?]*\b(?:remember|save|store|keep)\b"#,
          options: .regularExpression) != nil
        || text.range(
          of: #"^(?:hey\s+)?(?:please\s+)?(?:remember|save|store|keep)\b"#,
          options: .regularExpression) != nil
      if !politeCommand,
        text.range(of: #"\b(?:remember|save|store|keep)\b"#, options: .regularExpression) != nil
      {
        return false
      }
    }

    let passiveMentionPattern =
      #"\b(?:should|could|would)\s+(?:remember|save|store|keep)\b|\b(?:ability|able)\s+to\s+(?:remember|save|store|keep)\b"#
    guard text.range(of: passiveMentionPattern, options: .regularExpression) == nil else { return false }

    let thirdPartyCommandPattern =
      #"\b(?:ask|tell|have|get|let|want|need)\s+(?!you\b)\w+(?:\s+\w+){0,2}\s+to\s+(?:remember|save|store|keep)\b"#
    guard text.range(of: thirdPartyCommandPattern, options: .regularExpression) == nil else { return false }

    let directCommandPattern = #"^(?:hey\s+)?(?:please\s+)?(?:remember|save|store|keep)\b"#
    let sentenceCommandPattern = #"(?:^|[.!?,;]\s+)(?:please\s+)?(?:remember|save|store|keep)\b"#
    let delegatedCommandPattern = #"\b(?:want|need|ask)\s+(?:you\s+)?to\s+(?:please\s+)?(?:remember|save|store|keep)\b"#
    let rememberThatCommandPattern = #"(?:^|[.!?,;]\s+)(?:please\s+)?remember\s+that\b"#
    let anaphoricCommandPattern =
      #"\b(?:remember|save|store|keep)\s+(?:this|it|my|our|the following)\b"#
    let memoryPhrasePattern =
      #"\b(?:add this to memory|create a memory|make this a memory|save to memory|save as a memory|store(?:\s+this)? in memory|keep in mind(?:\s+that)?)\b"#
    let hasCommand =
      text.range(of: directCommandPattern, options: .regularExpression) != nil
      || text.range(of: sentenceCommandPattern, options: .regularExpression) != nil
      || text.range(of: delegatedCommandPattern, options: .regularExpression) != nil
      || text.range(of: rememberThatCommandPattern, options: .regularExpression) != nil
      || text.range(of: anaphoricCommandPattern, options: .regularExpression) != nil
      || text.range(of: memoryPhrasePattern, options: .regularExpression) != nil
    guard hasCommand else { return false }
    return text.range(
      of: #"\b(?:i|we|you|they)\s+(?:remember|save|store|keep)\b"#,
      options: .regularExpression) == nil
  }

  /// The desktop chat runtime prefixes every run input with a machine-generated
  /// clock preamble (ChatPrompts.currentTimePrompt: "# Current Time\n<iso>
  /// (<tz>)\n\n"). Authorization must judge the raw current user turn that
  /// follows it; strip exactly that prefix and nothing else, mirroring
  /// hasExplicitMemorySaveIntent in external-surface-tool-policy.ts.
  private nonisolated static let runtimeClockPreamblePattern = #"^# Current Time\n[^\n]*\n\n"#

  private nonisolated static func strippingRuntimeClockPreamble(_ text: String) -> String {
    guard
      let range = text.range(of: runtimeClockPreamblePattern, options: [.regularExpression])
    else { return text }
    return String(text[range.upperBound...])
  }

  /// Memory writes may paraphrase the user's fact, but the content must still
  /// be grounded in this turn. Verbatim spans pass; anaphoric-only commands
  /// ("remember this") carry no extractable fact here; otherwise a meaningful
  /// token overlap is required so invented facts cannot ride explicit save intent.
  nonisolated static func isMemoryContentGroundedInUserRequest(content: String, userText: String?) -> Bool {
    guard let userText else { return false }
    let normalizedContent = normalizeMemoryText(content)
    let normalizedUserText = normalizeMemoryText(userText)
    guard !normalizedContent.isEmpty, !normalizedUserText.isEmpty else { return false }
    if " \(normalizedUserText) ".contains(" \(normalizedContent) ") { return true }
    if isAnaphoricOnlyMemoryCommand(userText) { return true }

    let contentTokens = memoryGroundingTokens(content)
    guard !contentTokens.isEmpty else { return false }
    let promptTokens = Set(memoryGroundingTokens(userText))
    let overlap = contentTokens.filter { promptTokens.contains($0) }
    let required =
      contentTokens.count <= 2
      ? 1
      : max(2, Int(ceil(Double(contentTokens.count) * 0.5)))
    return overlap.count >= required
  }

  private nonisolated static func isAnaphoricOnlyMemoryCommand(_ prompt: String) -> Bool {
    let text = memoryCommandText(prompt)
    if text.range(of: foreignAnaphoricOnlyPattern, options: .regularExpression) != nil { return true }
    let hasDeicticCommand =
      text.range(of: #"\b(?:remember|save|store|keep)\s+(?:this|that|it)\b"#, options: .regularExpression) != nil
      || text.range(of: #"\b(?:add this to memory|make this a memory)\b"#, options: .regularExpression) != nil
    guard hasDeicticCommand else { return false }
    return memoryGroundingTokens(stripMemoryCommandPhrases(text)).count < 2
  }

  private nonisolated static func stripMemoryCommandPhrases(_ text: String) -> String {
    var stripped = text
    let replacements: [(String, String)] = [
      (#"^(?:hey\s+)?(?:please\s+)?(?:remember|save|store|keep)\b[:\s]*"#, ""),
      (#"\b(?:want|need|ask)\s+you\s+to\s+(?:please\s+)?(?:remember|save|store|keep)\b[:\s]*"#, ""),
      (#"\b(?:remember|save|store|keep)\s+(?:that|this|it|my|our|the following)\b[:\s,]*"#, ""),
      (
        #"\b(?:add this to memory|create a memory|make this a memory|save to memory|save as a memory|store(?:\s+this)? in memory|keep in mind(?:\s+that)?)\b[:\s]*"#,
        ""
      ),
    ]
    for (pattern, replacement) in replacements {
      stripped = stripped.replacingOccurrences(
        of: pattern,
        with: replacement,
        options: .regularExpression)
    }
    return stripped.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  private nonisolated static let memoryGroundingStopWords: Set<String> = [
    "a", "an", "and", "as", "at", "be", "been", "being", "but", "for", "from", "had", "has",
    "have", "hey", "i", "im", "in", "is", "it", "me", "my", "of", "on", "or", "please", "that",
    "the", "this", "to", "was", "were", "with", "you", "your",
    "keep", "remember", "save", "store",
  ]

  private nonisolated static func memoryGroundingTokens(_ value: String) -> [String] {
    normalizeMemoryText(value)
      .split(separator: " ")
      .flatMap { splitUnspacedToken(String($0)) }
      .filter { $0.count > 1 && !memoryGroundingStopWords.contains($0) }
  }

  /// Chinese, Japanese and Thai write no spaces, so such a run is compared in pairs of characters.
  private nonisolated static func splitUnspacedToken(_ token: String) -> [String] {
    let characters = Array(token)
    guard characters.count > 2,
      token.range(of: #"[\u0e00-\u0e7f\u3040-\u30ff\u4e00-\u9fff]"#, options: .regularExpression) != nil
    else { return [token] }
    return zip(characters, characters.dropFirst()).map { "\($0)\($1)" }
  }

  private nonisolated static func normalizeMemoryText(_ value: String) -> String {
    value
      .precomposedStringWithCompatibilityMapping
      .lowercased()
      .unicodeScalars
      .map { CharacterSet.alphanumerics.contains($0) ? String($0) : " " }
      .joined()
      .split(whereSeparator: \.isWhitespace)
      .joined(separator: " ")
  }

  nonisolated static func memoryCreationReceipt(_ memory: ServerMemory) -> String {
    var payload: [String: Any] = [
      "ok": true,
      "saved": true,
      "memory_id": memory.id,
      "message": "Memory saved; its lifecycle is managed by Omi.",
    ]
    if memory.tierIsExplicit {
      payload["layer"] = memory.tier.rawValue
      if memory.tier == .shortTerm {
        payload["message"] = "Memory saved to short-term memory; its lifecycle is managed by Omi."
      }
    }
    guard
      let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else {
      return "{\"ok\":true,\"saved\":true,\"memory_id\":\"\(memory.id)\"}"
    }
    return json
  }

  nonisolated static func memorySaveStatusUnknownResult() -> String {
    [
      #"{"ok":false,"status":"unknown","error":{"code":"memory_save_status_unknown","message":"Memory save status is unknown; the request may have reached Omi. Check memories before retrying."}}"#
    ].joined()
  }

  private nonisolated static func memorySaveFailureResult() -> String {
    [
      #"{"ok":false,"saved":false,"status":"failed","error":{"code":"memory_unavailable","message":"Memory could not be saved."}}"#
    ].joined()
  }

  private nonisolated static func isDefiniteMemorySaveRejection(_ error: Error) -> Bool {
    if case APIError.unauthorized = error { return true }
    guard case APIError.httpError(let statusCode, _) = error else { return false }
    return (400..<500).contains(statusCode) && ![408, 409, 429].contains(statusCode)
  }

  static func executeCreateMemory(
    _ arguments: [String: Any],
    originatingUserText: String?,
    originatingSurface: AgentSurfaceReference?,
    originatingClientScope: String?,
    expectedOwnerID: String?,
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot?,
    api: APIClient
  ) async -> String {
    guard
      isExplicitMemorySaveIntent(
        userText: originatingUserText,
        surfaceKind: originatingSurface?.surfaceKind),
      originatingClientScope == nil
    else {
      return [
        #"{"ok":false,"error":{"code":"explicit_user_intent_required","message":"Memory writes require "#,
        #"an explicit typed request to remember or save something."}}"#,
      ].joined()
    }
    guard let input = memoryCreationInput(arguments) else {
      return [
        #"{"ok":false,"error":{"code":"invalid_memory_content","message":"content must be 1-1000 "#,
        #"non-whitespace characters."}}"#,
      ].joined()
    }
    guard isMemoryContentGroundedInUserRequest(content: input.content, userText: originatingUserText) else {
      return [
        #"{"ok":false,"error":{"code":"memory_content_not_user_supplied","message":"Memory content must appear in "#,
        #"the current typed user request, in the language the user wrote."}}"#,
      ].joined()
    }
    guard
      let expectedOwnerID,
      let authorizationSnapshot,
      isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot)
    else { return authorizedOwnerChangedResult() }

    do {
      let memory = try await api.createMemory(
        content: input.content,
        visibility: "private",
        category: .manual,
        tags: [],
        expectedOwnerId: expectedOwnerID,
        authorizationSnapshot: authorizationSnapshot,
        allowsAuthRetry: false)
      guard isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot) else {
        return authorizedOwnerChangedResult()
      }
      return memoryCreationReceipt(memory)
    } catch {
      guard isExpectedOwnerCurrent(expectedOwnerID, authorizationSnapshot: authorizationSnapshot) else {
        return authorizedOwnerChangedResult()
      }
      log("Create memory tool failed: \(error.localizedDescription)")
      return isDefiniteMemorySaveRejection(error)
        ? memorySaveFailureResult()
        : memorySaveStatusUnknownResult()
    }
  }
}
