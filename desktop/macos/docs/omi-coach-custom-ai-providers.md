# Omi Coach Architecture and Custom AI Providers

**Reason for existence.** Identify the provider interfaces Omi Coach can reuse without adopting the main app’s account or backend. For user-visible behavior and acceptance checks, see [Omi Coach workflow parity](omi-coach-workflow-parity.md).

## 1. Main Omi vs Omi Coach

Main Omi (`OMIApp`) and Omi Coach (`PrivateCoachApp`) share the `desktop/macos/Desktop` SwiftPM package and dispatch at startup in `desktop/macos/Desktop/Sources/Startup/OmiEntryPoint.swift` before any cloud singleton initializes.

| Dimension | Main Omi (`OMIApp` + `backend/`) | Omi Coach (`PrivateCoachApp`, `com.omi.omi-coach`) |
| --- | --- | --- |
| Entry point | `OmiEntryPoint.main()` -> `OMIApp.main()` (`desktop/macos/Desktop/Sources/OmiApp.swift`) | `OmiEntryPoint.main()` -> `PrivateCoachApp.main()` (`desktop/macos/Desktop/Sources/MeetingCoach/PrivateCoachApp.swift`) |
| Storage | Firestore (`users/{uid}/conversations`, `memories`, `action_items`), Redis, Typesense, and a local SQLite cache | Owner-only GRDB SQLite under `~/Library/Application Support/Omi Dev Bundles/com.omi.omi-coach/Private/coach.sqlite`. [`DesktopStorageIdentity`](../Desktop/Sources/OmiSupport/DesktopLocalProfile.swift) derives the root from the bundle ID. |
| Audio & STT | Cloud WebSocket `/v4/listen` (`backend/routers/transcribe.py` -> `routers/listen/runtime.py`) with Deepgram/Soniox/Modulate/Parakeet (`backend/config/stt_provider_policy.py`), or mobile `CustomSttConfig` (`app/lib/models/custom_stt_config.dart`), or desktop `LocalTranscriptionService` | On-device two-channel capture (`CoachCaptureSession.swift`) using `LocalTranscriptionService` + `CoachSpeechModels` (FluidAudio Parakeet TDT CoreML, `ModelHub.offlineMode = true` during recording). No audio files written to disk |
| LLM Inference | Backend `get_llm(feature)` (`backend/utils/llm/clients.py`, `model_config.py`) routed through `llm_gateway` (`backend/llm_gateway/`) or `BYOK_HEADERS` (`backend/utils/byok.py`); desktop chat via `pi-mono` / `/v1/proxy/gemini` / `/v2/realtime/session` | `CoachModel` protocol (`desktop/macos/Desktop/Sources/MeetingCoach/CoachModel.swift`), defaulted to `AFMCoachModel` wrapping `AFMLocalInferenceAdapter` |
| Coaching & Tasks | Pusher subservice (`backend/pusher/`) runs post-conversation memory/action-item extraction; live proactive nudges | Live `CoachCardEngine` (last 6 turns, 20s cooldown, non-activating `CoachCardPanel` with `sharingType = .none`), post-session `CoachCommitmentExtractor`, single-window OCR `CoachChatWindowObserver` |
| Chat Agent | Backend tool-assisted chat over SSE (`/v2/messages`) | `CoachLocalAgent` uses a bounded structured-output loop (at most 3 reads, 5 results per read) over local keyword matches and task lists. Task edits require confirmation and a matching `expectedRevision`. |
| External Sharing | Cloud sync by default, MCP servers, webhooks | Explicit user-initiated share only: `CoachCodexClient` talks JSON-RPC over stdio to `OmiCoachShareHelper` (`codex app-server` in an App Sandbox container), or `CoachClaudeHandoff` copies concealed pasteboard text |

---

## 2. How Main Omi Handles Custom AI Providers (Reference Evidence)

The main app has separate seams for on-device language models, account-scoped provider keys, and mobile speech-to-text.

### 2.1 Desktop Local Inference Port (`LocalInferenceService`)
- **Files**: `desktop/macos/Desktop/Sources/LocalInference/LocalInferenceService.swift`, `LocalServerInferenceAdapter.swift`, `AFMLocalInferenceAdapter.swift`, `LocalInferenceRuntime.swift`.
- **Mechanism**: `LocalInferenceService` defines `generateStructured<T: Decodable>(prompt: String, schema: LocalInferenceJSONSchema) async throws -> T`.
- **Adapters**:
  - `AFMLocalInferenceAdapter`: bridges `LocalInferenceJSONSchema` into Apple's `GenerationSchema` via `AFMJSONSchemaBridge`.
  - `LocalServerInferenceAdapter`: sends `POST /v1/chat/completions` with `response_format: {"type": "json_schema", "json_schema": ...}` to an OpenAI-compatible localhost server (`127.0.0.1`, `localhost`, `::1`). `LocalInferenceLoopback.requireLoopback` rejects non-loopback hosts, and `LocalInferenceRedirectPolicy` refuses all HTTP redirects (`completionHandler(nil)`) so a local process cannot 307-redirect prompts to an external host.

### 2.2 Desktop & Backend BYOK (`APIKeyService` + `utils/byok.py` + `llm_gateway`)
- **Files**: `desktop/macos/Desktop/Sources/APIKeyService.swift`, `desktop/macos/Desktop/Sources/BYOKValidator.swift`, `backend/utils/byok.py`, `backend/routers/users.py`, `backend/utils/llm/providers.py`, `backend/llm_gateway/gateway/credentials.py`.
- **Mechanism**:
  1. `BYOKProvider` (`openai`, `anthropic`, `gemini`, `openrouter`, `deepgram`) stores raw keys in macOS `UserDefaults` (`APIKeyService.swift`), scoped to the signed-in user UID (`bindBYOKOwner`).
  2. `BYOKValidator.validateAll` pings each provider's cheapest auth-gated endpoint (`https://api.openai.com/v1/models`, `https://api.anthropic.com/v1/models`, `https://openrouter.ai/api/v1/key`, `https://generativelanguage.googleapis.com/v1beta/models`, `https://api.deepgram.com/v1/projects`).
  3. `APIClient.shared.activateBYOK` posts SHA-256 fingerprints (`sha256(key)`) to `POST /v1/users/me/byok-active` (`backend/routers/users.py:1231`), which stores server-peppered HMAC fingerprints (`peppered_fingerprint` in `backend/utils/byok.py:37`).
  4. BYOK-enabled requests can attach `X-BYOK-*` headers. `BYOKMiddleware` extracts those headers into request context. Authenticated request validation checks the enrolled fingerprints before the keys can be used. Eligible LLM calls can use a BYOK route or forward credentials to the internal gateway.

### 2.3 Mobile Custom STT (`CustomSttConfig`)
- **Files**: `app/lib/models/custom_stt_config.dart`, `app/lib/models/stt_provider.dart`, `app/lib/services/custom_stt_log_service.dart`.
- **Mechanism**: `SttProvider` supports `openai`, `openaiDiarize`, `deepgram`, `deepgramLive`, `falai`, `gemini`, `geminiLive`, `localWhisper`, `custom`, `customLive`, and `onDeviceWhisper`. `CustomSttConfig` configures `url`, `apiKey`, `model`, `language`, `requestType` (`multipart_form`, `raw_binary`, `json_base64`, `streaming`), `headers`, `params`, `audioFieldName`, and `schemaJson` (`SttResponseSchema` JSONPath-like extractor for segments, text, start/end timestamps, and speaker labels).

---

## 3. Omi Coach Current AI Architecture

In `desktop/macos/Desktop/Sources/MeetingCoach/`, all AI operations pass through three narrow boundaries:

```mermaid
flowchart LR
  subgraph Capture["Capture & OCR"]
    Mic["AudioCaptureService (Mic)"]
    Sys["System Audio Tap"]
    Win["CoachChatWindowObserver (ScreenCaptureKit OCR)"]
  end

  subgraph STT["Speech-to-Text Seam"]
    CSM["CoachSpeechModels\n(FluidAudio Parakeet)"]
    LTS["LocalTranscriptionService\n(WindowTranscriber closure)"]
  end

  subgraph Store["Private Storage"]
    DB[("CoachStore\n(coach.sqlite)")]
  end

  subgraph LLM["LLM Seam (CoachModel)"]
    CM["protocol CoachModel\ngenerate(type, prompt, schema)"]
    AFM["AFMCoachModel\n(AFMLocalInferenceAdapter)"]
  end

  subgraph Features["Coach Features"]
    CCE["CoachCardEngine\n(coach_card schema)"]
    CXE["CoachCommitmentExtractor\n(coach_commitments schema)"]
    CLA["CoachLocalAgent\n(coach_agent_step schema)"]
  end

  subgraph Share["Explicit Share Seam"]
    Codex["CoachCodexClient -> OmiCoachShareHelper"]
    Claude["CoachClaudeHandoff (Concealed Pasteboard)"]
  end

  Mic --> LTS
  Sys --> LTS
  CSM --> LTS
  LTS --> DB
  DB --> CCE
  DB --> CXE
  Win --> CXE
  DB --> CLA
  CCE --> CM
  CXE --> CM
  CLA --> CM
  CM --> AFM
  DB -.->|User edits & clicks Send| Share
```

### 3.1 The LLM Seam (`CoachModel`)
`desktop/macos/Desktop/Sources/MeetingCoach/CoachModel.swift`:
```swift
protocol CoachModel: Sendable {
  var contextWindowTokens: Int { get }
  func generate<T: Decodable & Sendable>(_ type: T.Type, prompt: String, schema: LocalInferenceJSONSchema)
    async throws -> T
}
```
Every LLM feature in `omi-coach` uses `CoachModel.generate` with a strict JSON schema:
1. **`CoachCardEngine`** (`CoachCardEngine.swift:153`): schema `coach_card` (`kind`, `text`, `sourceIds`). Validates that `sourceIds` is a non-empty subset of the 6 turns shown in `<<<SOURCE id=...>>>` blocks.
2. **`CoachCommitmentExtractor`** uses `coach_commitments`. It rejects items without a matching source quote after normalization. An invalid due date becomes no due date; it does not discard the task.
3. **`CoachLocalAgent`** uses `coach_agent_step`. It permits up to three `find_evidence` or `list_tasks` reads. It accepts `propose_task_change` only for a task it read, filters answer citations to seen IDs, and returns a step-limit message if it cannot finish.

### 3.2 The STT Seam (`LocalTranscriptionService.WindowTranscriber`)
`desktop/macos/Desktop/Sources/MeetingCoach/CoachWorkspace.swift:124` obtains a `LocalTranscriptionService.WindowTranscriber` (`@Sendable ([Float]) async throws -> WindowTranscript`) from `CoachSpeechModels.transcriber(for:)` and passes it into `CoachCaptureSession`. `CoachCaptureSession` runs two `LocalTranscriptionService` instances (one `.microphone`, one `.system`), feeding 16 kHz mono Float32 windows (up to 10s, closing early on 0.6s silence tail after >= 1.0s utterance) into the `WindowTranscriber` closure.

### 3.3 The Explicit Share Seam (`CoachCodexClient` & `CoachClaudeHandoff`)
`CoachShareTab` (`CoachViews.swift:474`) populates an editable `TextEditor` from a meeting transcript or open tasks and sends only when the user clicks an action.

---

## 4. Provider extension points

Coach does not have a custom provider picker, provider-key storage, or a network speech transcriber. `CoachWorkspace` injects one `CoachModel` and defaults it to `AFMCoachModel`. The main Omi backend, BYOK enrollment, and desktop `LocalInferenceRuntime` are not on that path.

| Boundary | Existing code to use when evaluating a change | Limit to verify |
| --- | --- | --- |
| Structured language model | [`CoachModel`](../Desktop/Sources/MeetingCoach/CoachModel.swift) is the Coach interface. [`LocalServerInferenceAdapter`](../Desktop/Sources/LocalInference/LocalServerInferenceAdapter.swift) is an existing loopback transport outside Coach. | The endpoint must accept the actual Coach schemas and request fields, not just the chat-completions path. The adapter refuses remote hosts and redirects. It currently logs part of non-success response bodies, which can echo input. Use synthetic data until that logging is safe for Coach. |
| Speech-to-text | [`WindowTranscriber`](../Desktop/Sources/LocalTranscriptionService.swift) accepts in-memory 16 kHz mono samples and returns a `WindowTranscript`. Coach wires the gap callback through [`CoachCaptureSession`](../Desktop/Sources/MeetingCoach/CoachCaptureSession.swift). | The microphone and system audio stay distinct. Failure remains a visible gap. Installing a custom transcriber is not equivalent to adopting the Flutter streaming protocol. |
| External text | [`CoachViews`](../Desktop/Sources/MeetingCoach/CoachViews.swift) exposes editable text under **Share**. The Codex helper receives only text selected for a send. The Claude handoff copies text; the user pastes it. | Connecting or validating a provider does not authorize sharing any evidence. Do not route capture, window OCR, extraction, or chat history through this boundary automatically. |

For a loopback implementation, keep the provider fixed through an in-flight session or operation. `CoachCardEngine`, `CoachMeetingExtraction`, and `CoachChatWindowObserver` capture the model or extractor they are constructed with. Changing a stored setting alone does not update those instances. Preserve source checks and task confirmation downstream of the provider. A provider response is data, not permission to issue tools or write tasks.

Main Omi’s BYOK integration is evidence for credential validation and typed failures, not a Coach dependency. Do not copy its account enrollment or place raw keys in preference files. If an explicit remote share later needs an API key, use Coach-scoped Keychain storage, bind the key to the chosen destination, and include it in **Erase Everything**. Remote inference and remote transcription require separate product decisions about what data may leave the Mac.

---

## 5. Verification

From the repository root:

```sh
xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests|AFMLocalInferenceAdapterTests|AFMJSONSchemaBridge|LocalServerInferenceAdapterTests'
```

**verify:** `grep -n 'requireLoopback(configuration.baseURL)' desktop/macos/Desktop/Sources/LocalInference/LocalServerInferenceAdapter.swift` checks that the existing adapter still checks the destination before sending a request.
