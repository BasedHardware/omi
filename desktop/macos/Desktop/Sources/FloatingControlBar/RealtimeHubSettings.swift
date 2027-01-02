import Foundation

// MARK: - Realtime Hub
//
// "Realtime-as-hub": instead of the cascade (STT → router → Claude → TTS), one
// realtime model is the single hub. It does in-session STT, reasoning, routing
// (as tool choice), and speaks the answer. Its tools call the EXISTING backend
// endpoints / app code — no new backend routes.
//
// The hub is the default voice path — there is no opt-in toggle. Every PTT turn
// routes through it whenever it can connect: BYOK users connect client-direct with
// their own key (see APIKeyService); managed users connect with a server-minted
// ephemeral token. When neither is available (no key, mint fails / not entitled) the
// turn falls back to the legacy STT cascade. The provider follows the user's "Voice
// Model" choice in Advanced settings (RealtimeOmniSettings) — no separate picker.

enum RealtimeHubProvider: String, Sendable, Equatable {
  case openai
  case gemini

  var displayName: String {
    switch self {
    case .openai: return "OpenAI Realtime"
    case .gemini: return "Gemini Live"
    }
  }

  /// Model for a client-direct (BYOK) connection. Managed sessions use the one the server
  /// named at mint (`HubAuth.modelID(for:)`).
  var modelID: String {
    switch self {
    case .openai: return "gpt-realtime-2.1"
    // Same Live model OMI already uses (RealtimeOmniProvider.geminiFlashLive).
    // NOTE (deviation): the original plan called for a TEXT-modality half-cascade
    // model spoken via AVSpeechSynthesizer, but Google deprecated the half-cascade
    // Live models — every model that currently exposes bidiGenerateContent is
    // native-audio and rejects TEXT modality (close 1007). Verified this model does
    // AUDIO + function calling; it speaks via native audio (24k PCM) played by
    // StreamingPCMPlayer, same as OpenAI.
    case .gemini: return "gemini-3.1-flash-live-preview"
    }
  }

  /// What a server too old to name its model minted the token for.
  var unnamedMintModelID: String {
    switch self {
    case .openai: return "gpt-realtime-2"
    case .gemini: return "gemini-3.1-flash-live-preview"
    }
  }

  /// The BYOK key this provider authenticates with (client-direct, Phase 1).
  var byokProvider: BYOKProvider {
    switch self {
    case .openai: return .openai
    case .gemini: return .gemini
    }
  }

  /// The other realtime provider — used by the hub's failover chain: when the
  /// Auto-selected provider can't connect, the hub tries this one before dropping to
  /// the legacy Claude cascade.
  var alternate: RealtimeHubProvider {
    switch self {
    case .openai: return .gemini
    case .gemini: return .openai
    }
  }
}

/// Body of `POST /v2/realtime/session`.
struct RealtimeMintRequest: Encodable {
  let provider: String
  /// Tells the server this app connects to the model named in the response.
  let serverModel = true

  enum CodingKeys: String, CodingKey {
    case provider
    case serverModel = "server_model"
  }
}

/// A minted provider token and the model the server minted it for (nil from a server too old
/// to name one).
struct RealtimeMintedToken: Decodable, Equatable {
  let token: String
  let model: String?
}

extension HubAuth {
  /// The model this credential connects to. A managed token follows the server's choice, so a
  /// provider retirement needs no app release; a BYOK key has only the app's own default.
  func modelID(for provider: RealtimeHubProvider) -> String {
    switch self {
    case .byokKey: return provider.modelID
    case .ephemeral(_, let model): return model ?? provider.unnamedMintModelID
    }
  }

  var openAIRealtimeURL: URL? {
    var endpoint = URLComponents(string: "wss://api.openai.com/v1/realtime")
    endpoint?.queryItems = [URLQueryItem(name: "model", value: modelID(for: .openai))]
    return endpoint?.url
  }
}

@MainActor
final class RealtimeHubSettings {
  static let shared = RealtimeHubSettings()

  private init() {}

  /// The hub provider follows the user's "Voice Model" choice in Advanced settings —
  /// there is no separate hub picker. The two map 1:1 (same underlying models), and
  /// `.auto` is already resolved to a concrete provider by `effectiveProvider`.
  var provider: RealtimeHubProvider {
    switch RealtimeOmniSettings.shared.effectiveProvider {
    case .gptRealtime2: return .openai
    case .geminiFlashLive, .auto: return .gemini
    }
  }

  /// Whether `candidate` is a provider the user actually picked for voice.
  ///
  /// `.auto` is the default and is not a pick. It resolves through `AutoModelSelector`
  /// (and falls back to Gemini Live), so treating it as a choice would spend a stored
  /// Gemini key on behalf of every user who never opened Advanced → Voice Model — a
  /// provider they never chose, selected by a benchmark rather than by them. Only an
  /// explicit selection unlocks a key that the Developer Keys provider does not already
  /// cover; `.auto` keeps the older, stricter rule.
  func isVoiceModelChoice(_ candidate: RealtimeHubProvider) -> Bool {
    RealtimeOmniSettings.shared.selectedProvider != .auto && candidate == provider
  }

  /// True when the hub can connect client-direct with the user's own provider key
  /// (BYOK / dev key). Managed users without a key connect via a minted ephemeral
  /// token instead (see RealtimeHubController.ensureWarm); both reach the hub.
  var canConnect: Bool {
    APIKeyService.selectedRealtimeBYOKKey(
      for: provider.byokProvider,
      chosenForVoice: isVoiceModelChoice(provider)) != nil
  }
}
