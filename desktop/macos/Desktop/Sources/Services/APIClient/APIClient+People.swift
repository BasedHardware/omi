import Foundation
import OmiWAL

// MARK: - People Models

struct Person: Codable, Identifiable {
  let id: String
  let name: String
  let createdAt: Date?
  let updatedAt: Date?
  let speechSamples: [String]
  let speechSampleTranscripts: [String]?
  let speechSamplesVersion: Int

  enum CodingKeys: String, CodingKey {
    case id, name
    case createdAt = "created_at"
    case updatedAt = "updated_at"
    case speechSamples = "speech_samples"
    case speechSampleTranscripts = "speech_sample_transcripts"
    case speechSamplesVersion = "speech_samples_version"
  }

  init(
    id: String,
    name: String,
    createdAt: Date? = nil,
    updatedAt: Date? = nil,
    speechSamples: [String] = [],
    speechSampleTranscripts: [String]? = nil,
    speechSamplesVersion: Int = 3
  ) {
    self.id = id
    self.name = name
    self.createdAt = createdAt
    self.updatedAt = updatedAt
    self.speechSamples = speechSamples
    self.speechSampleTranscripts = speechSampleTranscripts
    self.speechSamplesVersion = speechSamplesVersion
  }

  init(from decoder: Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    id = try container.decode(String.self, forKey: .id)
    name = try container.decode(String.self, forKey: .name)
    createdAt = try container.decodeIfPresent(Date.self, forKey: .createdAt)
    updatedAt = try container.decodeIfPresent(Date.self, forKey: .updatedAt)
    speechSamples = try container.decodeIfPresent([String].self, forKey: .speechSamples) ?? []
    speechSampleTranscripts = try container.decodeIfPresent(
      [String].self, forKey: .speechSampleTranscripts)
    speechSamplesVersion = try container.decodeIfPresent(Int.self, forKey: .speechSamplesVersion) ?? 3
  }
}

// MARK: - People API

extension APIClient {

  func getUserSubscription(authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil) async throws
    -> UserSubscriptionResponse
  {
    return try await get("v1/users/me/subscription", authorizationSnapshot: authorizationSnapshot)
  }

  func getTrialMetadata() async throws -> TrialMetadataResponse {
    return try await get("v1/users/me/trial")
  }

  func getAvailablePlans() async throws -> AvailablePlansResponse {
    return try await get("v1/payments/available-plans")
  }

  func getOverageInfo() async throws -> OverageInfoResponse {
    return try await get("v1/payments/overage-info")
  }

  func createCheckoutSession(priceId: String, promotionCode: String? = nil) async throws
    -> CheckoutSessionResponse
  {
    struct Request: Encodable {
      let priceId: String
      let promotionCode: String?

      enum CodingKeys: String, CodingKey {
        case priceId = "price_id"
        case promotionCode = "promotion_code"
      }
    }

    return try await post(
      "v1/payments/checkout-session",
      body: Request(priceId: priceId, promotionCode: promotionCode))
  }

  func upgradeSubscription(priceId: String, promotionCode: String? = nil) async throws
    -> UpgradeSubscriptionResponse
  {
    struct Request: Encodable {
      let priceId: String
      let promotionCode: String?

      enum CodingKeys: String, CodingKey {
        case priceId = "price_id"
        case promotionCode = "promotion_code"
      }
    }

    return try await post(
      "v1/payments/upgrade-subscription",
      body: Request(priceId: priceId, promotionCode: promotionCode))
  }

  func createCustomerPortalSession() async throws -> CustomerPortalResponse {
    return try await post("v1/payments/customer-portal")
  }

  /// Activate the Bring-Your-Own-Keys free plan on the backend.
  /// Sends SHA-256 fingerprints (never the keys themselves) so the backend
  /// can tell when the user rotates keys and re-validate.
  func activateBYOK(
    fingerprints: [String: String], authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil
  ) async throws {
    struct Request: Encodable {
      let fingerprints: [String: String]
    }
    struct Empty: Decodable {}
    let _: Empty = try await post(
      "v1/users/me/byok-active", body: Request(fingerprints: fingerprints), includeBYOK: false,
      authorizationSnapshot: authorizationSnapshot
    )
  }

  /// Deactivate BYOK (user cleared keys) so they return to the paid plan gate.
  func deactivateBYOK(authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil) async throws {
    try await delete(
      "v1/users/me/byok-active", includeBYOK: false, authorizationSnapshot: authorizationSnapshot)
  }

  /// Fetches all people for the current user
  func getPeople() async throws -> [Person] {
    return try await get("v1/users/people")
  }

  /// Creates a new person
  func createPerson(name: String) async throws -> Person {
    struct CreatePersonRequest: Encodable {
      let name: String
    }
    return try await post("v1/users/people", body: CreatePersonRequest(name: name))
  }

  /// Bulk assigns segments to a person or user
  func assignSegmentsBulk(
    conversationId: String,
    segmentIds: [String],
    isUser: Bool,
    personId: String?
  ) async throws {
    struct AssignBulkRequest: Encodable {
      let assignType: String
      let value: String?
      let segmentIds: [String]

      enum CodingKeys: String, CodingKey {
        case assignType = "assign_type"
        case value
        case segmentIds = "segment_ids"
      }
    }

    let body = AssignBulkRequest(
      assignType: isUser ? "is_user" : "person_id",
      value: isUser ? "true" : personId,
      segmentIds: segmentIds
    )

    guard let url = URL(string: baseURL + "v1/conversations/\(conversationId)/segments/assign-bulk") else {
      throw APIError.invalidResponse
    }
    var request = URLRequest(url: url)
    request.httpMethod = "PATCH"
    request.allHTTPHeaderFields = try await buildHeaders(requireAuth: true)
    request.httpBody = try JSONEncoder().encode(body)

    try await performVoidRequest(request)
  }

  struct SpeakerAssignmentReceipt: Decodable, Sendable {
    struct Segment: Decodable, Sendable {
      let id: String?
      let speakerId: Int?
      let personId: String?
      let isUser: Bool

      enum CodingKeys: String, CodingKey {
        case id
        case speakerId = "speaker_id"
        case personId = "person_id"
        case isUser = "is_user"
      }
    }

    let id: String
    let transcriptSegments: [Segment]

    enum CodingKeys: String, CodingKey {
      case id
      case transcriptSegments = "transcript_segments"
    }

    init(from decoder: Decoder) throws {
      let container = try decoder.container(keyedBy: CodingKeys.self)
      id = try container.decode(String.self, forKey: .id)
      transcriptSegments =
        try container.decodeIfPresent([Segment].self, forKey: .transcriptSegments) ?? []
    }
  }

  func assignConversationSpeaker(
    conversationId: String,
    speakerId: Int,
    personId: String
  ) async throws -> SpeakerAssignmentReceipt {
    var components = URLComponents(
      string: baseURL + "v1/conversations/\(conversationId)/assign-speaker/\(speakerId)")
    components?.queryItems = [
      URLQueryItem(name: "assign_type", value: "person_id"),
      URLQueryItem(name: "value", value: personId),
    ]
    guard let url = components?.url else {
      throw APIError.invalidResponse
    }
    var request = URLRequest(url: url)
    request.httpMethod = "PATCH"
    request.allHTTPHeaderFields = try await buildHeaders(requireAuth: true)

    return try await performRequest(request)
  }

  // MARK: - LLM Usage

  func recordLlmUsage(
    inputTokens: Int,
    outputTokens: Int,
    cacheReadTokens: Int,
    cacheWriteTokens: Int,
    totalTokens: Int,
    costUsd: Double,
    account: String = "omi"
  ) async {
    struct Req: Encodable {
      let input_tokens: Int
      let output_tokens: Int
      let cache_read_tokens: Int
      let cache_write_tokens: Int
      let total_tokens: Int
      let cost_usd: Double
      let account: String
    }
    struct Res: Decodable { let status: String }
    do {
      let _: Res = try await post(
        "v1/users/me/llm-usage",
        body: Req(
          input_tokens: inputTokens,
          output_tokens: outputTokens,
          cache_read_tokens: cacheReadTokens,
          cache_write_tokens: cacheWriteTokens,
          total_tokens: totalTokens,
          cost_usd: costUsd,
          account: account
        ))
    } catch {
      log("APIClient: LLM usage record failed: \(error.localizedDescription)")
    }
  }

  func fetchTotalOmiAICost() async -> Double? {
    struct Res: Decodable { let total_cost_usd: Double }
    do {
      log("APIClient: Fetching total Omi AI cost from backend")
      let res: Res = try await get("v1/users/me/llm-usage/total")
      log(
        "APIClient: Total Omi AI cost from backend: $\(String(format: "%.4f", res.total_cost_usd))")
      return res.total_cost_usd
    } catch {
      log("APIClient: LLM total cost fetch failed: \(error.localizedDescription)")
      return nil
    }
  }

  // MARK: - Chat Usage Quota

  /// Current-month chat usage + the plan's cap. Backed by Python backend
  /// endpoint `/v1/users/me/usage-quota` which reads `users/{uid}/llm_usage/*`.
  struct ChatAtCap: Decodable, Equatable {
    let state: String
    let title: String
    let body: String
    let resetAt: Int
    let resetLine: String
    let trigger: String
    let upgradePlan: String?
    let upgradeLabel: String?
    var active: Bool {
      state == "paused" && trigger == "usage_budget" && Double(resetAt) > Date().timeIntervalSince1970
    }
    enum CodingKeys: String, CodingKey {
      case state, title, body, trigger
      case resetAt = "reset_at"
      case resetLine = "reset_line"
      case upgradePlan = "upgrade_plan"
      case upgradeLabel = "upgrade_label"
    }
  }

  struct ChatUsageQuota: Decodable {
    var chatAtCap: ChatAtCap? = nil
    var usesSharedBudget: Bool? = nil
    let plan: String  // display name: "Free" | "Plus" | "Pro"
    let planType: String  // internal id: "basic" | "unlimited" | "architect"
    let unit: String  // "questions" | "cost_usd"
    let used: Double
    let limit: Double?  // nil means unlimited
    let percent: Double
    let allowed: Bool
    let resetAt: Int?  // unix seconds — start of next UTC month
    /// Catalog exhaustion policy: true means passing `limit` bills overage
    /// instead of blocking, so `allowed == false` is not a reason to refuse a
    /// send. Absent on servers predating the field, where the old hard-cap
    /// reading is the safe one.
    let isOveragePlan: Bool?

    enum CodingKeys: String, CodingKey {
      case plan
      case planType = "plan_type"
      case unit
      case used
      case limit
      case percent
      case allowed
      case resetAt = "reset_at"
      case isOveragePlan = "is_overage_plan"
      case chatAtCap = "chat_at_cap"
      case usesSharedBudget = "uses_shared_budget"
    }
  }

  func fetchChatUsageQuota(
    authorizationSnapshot: RuntimeOwnerAuthorizationSnapshot? = nil
  ) async -> ChatUsageQuota? {
    do {
      let res: ChatUsageQuota = try await get(
        "v1/users/me/usage-quota",
        authorizationSnapshot: authorizationSnapshot)
      log(
        "APIClient: Quota plan=\(res.plan) unit=\(res.unit) used=\(res.used) limit=\(res.limit ?? -1) allowed=\(res.allowed)"
      )
      return res
    } catch {
      log("APIClient: Chat quota fetch failed: \(error.localizedDescription)")
      return nil
    }
  }

  // MARK: - API Keys

  struct ApiKeysResponse: Decodable {
    let deepgramApiKey: String?
    let geminiApiKey: String?
    let firebaseApiKey: String?
    let googleCalendarApiKey: String?

    enum CodingKeys: String, CodingKey {
      case deepgramApiKey = "deepgram_api_key"
      case geminiApiKey = "gemini_api_key"
      case firebaseApiKey = "firebase_api_key"
      case googleCalendarApiKey = "google_calendar_api_key"
    }
  }

  func fetchApiKeys() async throws -> ApiKeysResponse {
    return try await get("v1/config/api-keys", customBaseURL: rustBackendURL)
  }

  struct TtsSynthesizeRequest: Encodable {
    let text: String
    let voiceId: String
    let instructions: String?

    enum CodingKeys: String, CodingKey {
      case text
      case voiceId = "voice_id"
      case instructions
    }
  }

  func synthesizeSpeech(request body: TtsSynthesizeRequest) async throws -> Data {
    let base = rustBackendURL
    guard !base.isEmpty, let url = URL(string: base + "v1/tts/synthesize") else {
      throw APIError.invalidResponse
    }
    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    request.timeoutInterval = 60
    request.allHTTPHeaderFields = try await buildHeaders()
    request.httpBody = try JSONEncoder().encode(body)

    // This desktop-backend route can surface upstream OpenAI/BYOK credential
    // failures as HTTP 401. Refresh the Firebase header once in case it is stale,
    // but never let a voice-only provider failure invalidate the Omi session.
    // Only remap to providerAuth when the body is OpenAI-shaped — a bare/Firebase
    // 401 after refresh is a real login failure and must require re-auth.
    let (data, httpResponse) = try await performAuthenticatedData(
      for: request,
      authPolicy: .providerCredentialBoundary
    )

    if httpResponse.statusCode == 401 {
      let detail = (try? JSONDecoder().decode(APIErrorPayload.self, from: data))?.preferredMessage
      if detail?.hasPrefix("OpenAI TTS request failed:") == true {
        let mode: CredentialAuthMode = APIKeyService.selectedBYOKLLMProvider == .openai ? .byok : .managed
        throw CredentialHealthError.providerAuth(
          provider: .openai,
          mode: mode,
          message: mode == .byok
            ? "Your OpenAI key was rejected. Update it in Settings."
            : "OpenAI authentication failed. Voice responses are using fallback."
        )
      }
      await invalidateSessionAfterUnauthorized(
        endpoint: endpointLabel(for: request),
        signOutOn401: true
      )
      throw APIError.unauthorized
    }

    if httpResponse.statusCode == 429 {
      let detail = (try? JSONDecoder().decode(APIErrorPayload.self, from: data))?.preferredMessage
      if detail?.hasPrefix("OpenAI TTS request failed:") == true {
        throw CredentialHealthError.providerQuota(
          provider: .openai,
          message: "OpenAI voice quota was exceeded. Voice responses are using fallback."
        )
      }
      throw APIError.httpError(statusCode: httpResponse.statusCode, detail: detail)
    }
    guard (200...299).contains(httpResponse.statusCode) else {
      throw APIError.httpError(statusCode: httpResponse.statusCode)
    }

    return data
  }

  /// Streams the desktop TTS response in bounded chunks. The request and status
  /// mapping intentionally mirror `synthesizeSpeech` so progressive playback is
  /// compatible with both buffered and chunked backend implementations.
  func synthesizeSpeechStream(
    request body: TtsSynthesizeRequest,
    stallTimeout: TimeInterval = 10
  ) async throws -> AsyncThrowingStream<Data, Error> {
    let base = rustBackendURL
    guard !base.isEmpty, let url = URL(string: base + "v1/tts/synthesize") else {
      throw APIError.invalidResponse
    }
    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    // Foundation resets the request timer whenever response data arrives. This
    // bounds a silent upstream stall without imposing a whole-response deadline.
    request.timeoutInterval = stallTimeout
    request.allHTTPHeaderFields = try await buildHeaders()
    request.httpBody = try JSONEncoder().encode(body)

    return AsyncThrowingStream { continuation in
      let task = Task {
        do {
          let (errorBody, httpResponse) = try await self.performAuthenticatedStreamingData(
            for: request,
            authPolicy: .providerCredentialBoundary,
            onChunk: { continuation.yield($0) }
          )

          if httpResponse.statusCode == 401 {
            let detail = (try? JSONDecoder().decode(APIErrorPayload.self, from: errorBody))?.preferredMessage
            if detail?.hasPrefix("OpenAI TTS request failed:") == true {
              let mode: CredentialAuthMode =
                APIKeyService.selectedBYOKLLMProvider == .openai ? .byok : .managed
              throw CredentialHealthError.providerAuth(
                provider: .openai,
                mode: mode,
                message: mode == .byok
                  ? "Your OpenAI key was rejected. Update it in Settings."
                  : "OpenAI authentication failed. Voice responses are using fallback."
              )
            }
            await self.invalidateSessionAfterUnauthorized(
              endpoint: self.endpointLabel(for: request),
              signOutOn401: true
            )
            throw APIError.unauthorized
          }

          if httpResponse.statusCode == 429 {
            let detail = (try? JSONDecoder().decode(APIErrorPayload.self, from: errorBody))?.preferredMessage
            if detail?.hasPrefix("OpenAI TTS request failed:") == true {
              throw CredentialHealthError.providerQuota(
                provider: .openai,
                message: "OpenAI voice quota was exceeded. Voice responses are using fallback."
              )
            }
            throw APIError.httpError(statusCode: httpResponse.statusCode, detail: detail)
          }
          guard (200...299).contains(httpResponse.statusCode) else {
            throw APIError.httpError(statusCode: httpResponse.statusCode)
          }
          continuation.finish()
        } catch {
          continuation.finish(throwing: error)
        }
      }
      continuation.onTermination = { @Sendable _ in task.cancel() }
    }
  }

}
