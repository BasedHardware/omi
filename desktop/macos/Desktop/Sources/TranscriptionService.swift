import Combine
import Foundation

/// Service for real-time speech-to-text transcription.
/// Conversation capture: Python backend `/v4/listen` WebSocket (speech profiles, speaker assignment, memory events).
/// PTT live streaming: Python backend `/v2/voice-message/transcribe-stream` WebSocket (transcription only).
/// PTT batch: Python backend `/v2/voice-message/transcribe` REST API.
/// Full stereo batch: removed (formerly Rust proxy Deepgram, now dead code).
class TranscriptionService: @unchecked Sendable {

  // MARK: - Types

  /// Streaming mode determines which backend endpoint and parameters are used.
  enum StreamingMode {
    /// Conversation capture via `/v4/listen` — full pipeline with speech profiles,
    /// speaker assignment, memory creation events, and conversation lifecycle.
    case conversation
    /// PTT live transcription via `/v2/voice-message/transcribe-stream` — transcription only,
    /// no conversation lifecycle. Supports "finalize" text message for flush.
    case ptt

    var telemetryLabel: String {
      switch self {
      case .conversation: return "conversation"
      case .ptt: return "ptt"
      }
    }
  }

  /// Translation from backend (lang code + translated text)
  struct BackendTranslation: Decodable {
    let lang: String
    let text: String
  }

  /// The backend-selected provider for one pre-recorded PTT request.
  struct BatchTranscriptionResult: Equatable {
    let transcript: String?
    let provider: String?
    let model: String?
  }

  /// Transcript segment from Python backend
  /// Matches `models.transcript_segment.TranscriptSegment` on the backend
  struct BackendSegment: Decodable {
    let id: String?
    /// Mutable so ingest can strip the assistant's own playback off the front of a segment
    /// the user talked over (`VoicePlaybackEchoPolicy`) before it reaches the transcript,
    /// the wake word, or persistence.
    var text: String
    let speaker: String?  // e.g. "SPEAKER_00"
    let speaker_id: Int?
    let is_user: Bool
    let person_id: String?
    let start: Double
    let end: Double
    let translations: [BackendTranslation]?
  }

  /// Message event (from `/v4/listen` only — not used by PTT transcribe-stream)
  /// JSON object with a `type` field indicating the event kind
  struct ListenEvent {
    let type: String
    let raw: [String: Any]  // Full JSON for event-specific fields
  }

  /// Callback types
  typealias BackendSegmentsHandler = ([BackendSegment]) -> Void
  typealias ListenEventHandler = (ListenEvent) -> Void
  typealias ErrorHandler = (Error) -> Void
  typealias ConnectionHandler = () -> Void

  enum TranscriptionError: LocalizedError {
    case missingBackendURL
    case connectionFailed(Error)
    case invalidResponse
    case payloadTooLarge
    case webSocketError(String)

    var errorDescription: String? {
      switch self {
      case .missingBackendURL:
        return "Python backend URL not configured (OMI_PYTHON_API_URL or api.omi.me)"
      case .connectionFailed(let error):
        return "Connection failed: \(error.localizedDescription)"
      case .invalidResponse:
        return "Invalid response from backend"
      case .payloadTooLarge:
        return "Recording too long — keep it under 5 minutes"
      case .webSocketError(let message):
        return "WebSocket error: \(message)"
      }
    }
  }

  // MARK: - Properties

  private let apiKey: String
  private var webSocketTask: URLSessionWebSocketTask?
  /// Main-actor owned; see attachClientState().
  private var clientStateSubscription: AnyCancellable?
  private var urlSession: URLSession?
  private var webSocketDelegate: WebSocketConnectionDelegate?
  // Internal for @testable import access in unit tests
  var isConnected = false
  var shouldReconnect = false

  // Callbacks
  private var onBackendSegments: BackendSegmentsHandler?
  private var onListenEvent: ListenEventHandler?
  private var onError: ErrorHandler?
  private var onConnected: ConnectionHandler?
  private var onDisconnected: ConnectionHandler?

  // Configuration
  private let language: String
  private let sampleRate = 16000
  private let encoding = "linear16"
  private let channels = 1  // Always mono for Python backend streaming
  private let streamingMode: StreamingMode
  private let contextKeywords: [String]
  private let clientConversationId: String?
  private let conversationRole: MeetingConversationBoundaryPolicy.Role

  /// Python backend base URL for transcription endpoints.
  /// Resolution order: explicit OMI_PYTHON_API_URL → production https://api.omi.me/
  /// NOTE: Do NOT fall back to OMI_DESKTOP_API_URL — that points to the Rust desktop-backend
  /// (Cloud Run), which does not have /v2/voice-message/* or /v4/listen endpoints.
  // Resolve at use time. BundleEnvironment loads the packaged tuple during
  // startup, and a static snapshot could otherwise freeze a value touched
  // before that load (or retain a prior value in an in-process test).
  static var pythonBackendBaseURL: String {
    DesktopBackendEnvironment.pythonBaseURL()
  }

  private static func sanitizedContextKeywords(_ keywords: [String]) -> [String] {
    let stopWords: Set<String> = [
      "about", "after", "again", "all", "also", "and", "app", "are", "ask", "back", "browser", "but", "can",
      "chat", "code", "done", "each", "for", "from", "get", "has", "have", "help", "here", "home", "how",
      "into", "just", "like", "means", "more", "next", "not", "now", "open", "question", "read", "right",
      "said", "screen", "sent", "show", "some", "task", "test", "text", "that", "the", "this", "time",
      "use", "user", "voice", "was", "what", "when", "window", "with", "you", "your",
    ]
    var seen = Set<String>()
    var result: [String] = []
    for keyword in ["Omi", "OMI"] + keywords {
      let normalized =
        keyword
        .replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
        .trimmingCharacters(in: .whitespacesAndNewlines)

      let pattern = #"\b[A-Za-z][A-Za-z'\-]{1,31}\b"#
      guard let regex = try? NSRegularExpression(pattern: pattern) else { continue }
      let nsText = normalized as NSString
      let matches = regex.matches(in: normalized, range: NSRange(location: 0, length: nsText.length))

      for match in matches {
        let term = nsText.substring(with: match.range)
        let key = term.lowercased()
        guard term.count >= 2 && term.count <= 32 else { continue }
        guard !stopWords.contains(key), !seen.contains(key) else { continue }
        seen.insert(key)
        result.append(term)
        if result.count >= 40 {
          return result
        }
      }
    }
    return result
  }

  // Reconnection (internal for @testable import)
  var reconnectAttempts = 0
  let maxReconnectAttempts = 10
  private var reconnectTask: Task<Void, Never>?
  /// When the current socket opened. Opening is not proof of health: a server that accepts
  /// and then closes must keep climbing the backoff, so only a socket that stayed open for
  /// `stableConnectionSeconds`, or a delivered segment, restores the reconnect budget.
  var connectedAt: Date?
  static let stableConnectionSeconds: TimeInterval = 120

  /// See `LongReconnectBuffer`. Conversation sessions only: a PTT stream must flush everything ahead of "finalize".
  /// Read once per session. Internal so tests can exercise both settings.
  var longReconnectBuffer = false

  // Watchdog: detect stale connections where WebSocket dies silently
  private var watchdogTask: Task<Void, Never>?
  private var lastDataReceivedAt: Date?
  private let watchdogInterval: TimeInterval = 30.0  // Check every 30 seconds
  private let staleThreshold: TimeInterval = 60.0  // Reconnect if no data for 60 seconds

  // Audio buffering
  private var audioBuffer = Data()
  private let audioBufferSize = 3200  // ~100ms of 16kHz 16-bit audio (16000 * 2 * 0.1)
  private let audioBufferLock = NSLock()

  /// Reconnect replay buffer: PCM that arrived while the socket was down or still
  /// handshaking, sent in order on the next open before any live audio. Guarded by
  /// `audioBufferLock`. Past `pendingAudioLimit` the oldest chunks are dropped so a long
  /// outage cannot grow memory unboundedly.
  /// `handleDisconnection` / `cleanupAndReconnect` keep it; `stop(discardBufferedAudio: true)` clears it.
  private var pendingAudio: [Data] = []
  private var pendingAudioBytes = 0
  private var pendingAudioTruncatedBytes = 0
  private var pendingAudioReplayedBytes = 0
  /// 360 s at 16 kHz s16le, 11.52 MB. Covers all ten reconnect attempts: 222 s of backoff
  /// plus a 10 s connect timeout each. Same limit as the Windows client.
  static let maxPendingAudioBytes = 11_520_000
  /// The limit with the kill switch set: ~120 s, as in `RealtimeOmniService`.
  static let shortPendingAudioBytes = 3_840_000
  private var pendingAudioLimit: Int {
    longReconnectBuffer ? Self.maxPendingAudioBytes : Self.shortPendingAudioBytes
  }
  /// Replayed chunks are coalesced into frames of at most this size (1 s) so a long
  /// replay is a bounded number of socket sends.
  private static let pendingAudioFlushFrameBytes = 32_000
  /// Replay pace: 5 s goes out when the socket opens, then 1 s every 0.5 s. That is twice
  /// real time, the rate the server itself catches up at; sent all at once, a long outage
  /// would overrun the server's 90 s transcription replay window.
  static let replayBurstBytes = 160_000
  private static let replayTickSeconds: TimeInterval = 0.5
  /// How long finalization waits for a stopped recording to send its last audio. Sending
  /// goes on after that, see `startTailDrain`.
  static let tailDrainSeconds: TimeInterval = 10
  private(set) var tailDrain: Task<Void, Never>?
  /// Finishes when the stopped session has nothing left to send and is closed.
  private(set) var tailDelivery: Task<Void, Never>?
  /// The user signed in right now. Internal so tests can sign in without shared defaults.
  var signedInUserId: () -> String? = {
    let id = UserDefaults.standard.string(forKey: .authUserId)?.trimmingCharacters(in: .whitespacesAndNewlines)
    return id?.isEmpty == false ? id : nil
  }
  /// The signed-in user when this session started.
  private var sessionOwnerId: String?
  /// Set once the recording has stopped and only its tail is left to send. Only this user's
  /// credentials may send it.
  private var tailOwnerId: String?
  /// The server closed with a policy violation, e.g. the conversation was deleted.
  private var tailRefused = false
  private var tailClosed = false
  /// True while a replay is draining. Guarded by `audioBufferLock`, as is the task.
  private var replayPacerRunning = false
  private var replayPacerTask: Task<Void, Never>?
  #if DEBUG
    /// Test seam: when set, receives each outgoing audio frame instead of the socket.
    /// Returning `false` simulates a failed send. Every completion (success or failure)
    /// runs on `sendCompletionQueueForTesting`, as URLSession runs it off the sending thread.
    var audioFrameSinkForTesting: ((Data) -> Bool)?
    let sendCompletionQueueForTesting = DispatchQueue(label: "TranscriptionService.sendCompletionForTesting")
    /// Test seam: when set, `connect()` calls this instead of fetching auth and opening a socket.
    var connectHookForTesting: (() -> Void)?
    /// Test seam: the test calls `sendNextPacedReplay()` itself instead of waiting for ticks.
    var replayPacerIsManualForTesting = false
    /// Test seam: replaces the exponential reconnect backoff delay.
    var reconnectDelayOverrideForTesting: TimeInterval?
  #endif

  /// Bumped on every socket open. Each send is bound to the generation it went out on,
  /// so a late callback from a replaced socket can neither tear down its successor nor
  /// lose its frame.
  private var socketGeneration = 0

  /// Frames sent on one socket generation (both replay batches and live sends). A frame
  /// whose send fails goes back into `pendingAudio` at `restoredCount`, so failed frames
  /// keep their order ahead of audio deferred after the failure. While any send from an
  /// older socket is still outstanding, a newer socket holds all audio in `pendingAudio`
  /// until the old socket's sends settle, so a late failure is restored ahead of
  /// everything the new socket sends.
  private final class ReplayBatch: @unchecked Sendable {  // mutated only under audioBufferLock
    let generation: Int
    /// Frames handed to the socket whose send has not reported back, in send order.
    private(set) var inFlight: [(id: Int, frame: Data)] = []
    var restoredCount = 0
    private var lastFrameId = 0
    init(generation: Int) { self.generation = generation }

    func add(_ frame: Data) -> Int {
      lastFrameId += 1
      inFlight.append((lastFrameId, frame))
      return lastFrameId
    }

    func remove(_ id: Int) { inFlight.removeAll { $0.id == id } }
  }
  private var unsettledReplayBatch: ReplayBatch?

  /// True while sends from an older socket are still in flight. Caller holds `audioBufferLock`.
  private var awaitingStaleReplayLocked: Bool {
    guard let batch = unsettledReplayBatch else { return false }
    return batch.generation != socketGeneration
  }

  // MARK: - Initialization

  /// Initialize the transcription service for streaming.
  /// - Parameters:
  ///   - language: Language code for transcription (e.g., "en", "uk", "ru", "multi" for auto-detect)
  ///   - mode: Streaming mode — `.conversation` for `/v4/listen` (default), `.ptt` for `/v2/voice-message/transcribe-stream`
  init(
    language: String = "en",
    mode: StreamingMode = .conversation,
    contextKeywords: [String] = [],
    clientConversationId: String? = nil,
    conversationRole: MeetingConversationBoundaryPolicy.Role = .ambient
  ) throws {
    self.apiKey = ""  // Not needed — Python backend uses Firebase auth
    self.language = language
    self.streamingMode = mode
    self.contextKeywords = Self.sanitizedContextKeywords(contextKeywords)
    self.clientConversationId = clientConversationId?.trimmingCharacters(in: .whitespacesAndNewlines)
    self.conversationRole = conversationRole
    self.longReconnectBuffer = mode == .conversation && LongReconnectBuffer.isEnabled
    log(
      "TranscriptionService: Initialized for \(mode == .conversation ? "/v4/listen" : "/v2/voice-message/transcribe-stream"), language=\(language), contextKeywords=\(self.contextKeywords.count)"
    )
  }

  /// Initialize for batch (PTT) mode only — uses Python backend `/v2/voice-message/transcribe`
  /// - Parameters:
  ///   - apiKey: Ignored (kept for API compatibility with callers)
  ///   - language: Language code
  ///   - forBatchOnly: Must be true
  init(apiKey: String? = nil, language: String = "en", forBatchOnly: Bool) throws {
    guard forBatchOnly else {
      throw TranscriptionError.webSocketError("Use init(language:) for streaming mode")
    }
    // Batch mode uses Firebase auth + Python backend — no DG key needed
    self.apiKey = ""
    self.language = language
    self.streamingMode = .ptt  // Batch doesn't stream, but PTT is the correct context
    self.contextKeywords = []
    self.clientConversationId = nil
    self.conversationRole = .ambient
    log("TranscriptionService: Initialized for batch (PTT) mode via Python backend")
  }

  // MARK: - Legacy Streaming API (PTT backward compatibility)

  /// Legacy init with channels parameter — used by PushToTalkManager for PTT live mode.
  /// Routes to `/v2/voice-message/transcribe-stream` (PTT-only transcription).
  convenience init(language: String = "en", channels: Int, contextKeywords: [String] = []) throws {
    try self.init(language: language, mode: .ptt, contextKeywords: contextKeywords)
  }

  /// Flush remaining audio and (for PTT mode) tell the backend to finalize transcription.
  /// PTT live mode calls this to get the final transcript segment before closing.
  /// In PTT mode, sends a "finalize" text message so the backend flushes any sub-threshold
  /// audio to Deepgram and triggers its endpointing/finalization.
  /// In conversation mode, just flushes the local audio buffer (no "finalize" — `/v4/listen`
  /// manages its own endpointing via the pusher pipeline).
  func finishStream() {
    flushAudioBuffer()

    // Only PTT mode uses the "finalize" protocol — conversation mode (/v4/listen) doesn't support it
    guard streamingMode == .ptt else { return }
    guard isConnected, let webSocketTask = webSocketTask else { return }
    let message = URLSessionWebSocketTask.Message.string("finalize")
    webSocketTask.send(message) { error in
      if let error = error {
        logError("TranscriptionService: finishStream send error", error: error)
      }
    }
  }

  // MARK: - Public Methods (Streaming)

  /// Start the streaming transcription service (endpoint selected by `streamingMode`)
  func start(
    onSegments: @escaping BackendSegmentsHandler,
    onEvent: @escaping ListenEventHandler,
    onError: ErrorHandler? = nil,
    onConnected: ConnectionHandler? = nil,
    onDisconnected: ConnectionHandler? = nil
  ) {
    self.onBackendSegments = onSegments
    self.onListenEvent = onEvent
    self.onError = onError
    self.onConnected = onConnected
    self.onDisconnected = onDisconnected
    self.shouldReconnect = true
    self.reconnectAttempts = 0
    self.sessionOwnerId = signedInUserId()

    connect()
  }

  /// Stop the transcription service. Returns the PCM it could not send (WS-1), so a caller
  /// that starts a replacement session can hand it over with `enqueueReplayPrefix`: the
  /// replay buffer and partial chunk when the socket is down, and with the long buffer also
  /// a replay this stop cuts short and frames still being sent. Empty when everything was
  /// sent or when `discardBufferedAudio` is set.
  ///
  /// `drainsTail` is for a stop with no replacement session: this session keeps that tail and
  /// sends it itself, reconnecting if it has to. `tailDrain` finishes when it is sent, or
  /// after `tailDrainSeconds`.
  @discardableResult
  func stop(discardBufferedAudio: Bool = false, drainsTail: Bool = false) -> Data {
    if drainsTail, !discardBufferedAudio, startTailDrain() { return Data() }
    // Flush or take before `shouldReconnect` drops and before `disconnect()` clears
    // `isConnected`: a connected stop must still send on this socket.
    let unsent = discardBufferedAudio ? Data() : flushOrTakePendingAudio()
    shouldReconnect = false
    reconnectTask?.cancel()
    reconnectTask = nil
    watchdogTask?.cancel()
    watchdogTask = nil

    if discardBufferedAudio {
      // Owner replacement revokes the authority to send buffered audio.
      audioBufferLock.lock()
      audioBuffer = Data()
      pendingAudio.removeAll()
      pendingAudioBytes = 0
      pendingAudioTruncatedBytes = 0
      pendingAudioReplayedBytes = 0
      unsettledReplayBatch = nil
      audioBufferLock.unlock()
    }

    disconnect()
    return unsent
  }

  /// Audio captured but not known to be sent. Caller holds `audioBufferLock`.
  private var hasUnsentTailLocked: Bool {
    !pendingAudio.isEmpty || !(unsettledReplayBatch?.inFlight.isEmpty ?? true)
  }

  /// Move the partial live chunk behind the replay buffer; it is the newest audio.
  /// Caller holds `audioBufferLock`.
  private func queuePartialChunkLocked() {
    guard !audioBuffer.isEmpty else { return }
    pendingAudio.append(audioBuffer)
    pendingAudioBytes += audioBuffer.count
    audioBuffer = Data()
  }

  /// Connected and caught up: send the partial chunk on this socket and return empty.
  /// Otherwise: take everything not known to be sent, oldest first, and clear it. The caller
  /// cancels the socket next, which would throw away a tail handed to it now.
  private func flushOrTakePendingAudio() -> Data {
    audioBufferLock.lock()
    if isConnected && !awaitingStaleReplayLocked && !(longReconnectBuffer && hasUnsentTailLocked) {
      queuePartialChunkLocked()
      flushPendingAudioLocked(maxBytes: .max)  // releases audioBufferLock
      return Data()
    }
    // Frames restored after a failure are older than those still being sent, and those are
    // older than the rest. Any deferral moves the partial chunk into pendingAudio first, so
    // a partial still here is the newest.
    let batch = longReconnectBuffer ? unsettledReplayBatch : nil
    let restoredCount = min(batch?.restoredCount ?? 0, pendingAudio.count)
    var unsent = Data(capacity: pendingAudioBytes + audioBuffer.count)
    for chunk in pendingAudio.prefix(restoredCount) { unsent.append(chunk) }
    for sending in batch?.inFlight ?? [] { unsent.append(sending.frame) }
    for chunk in pendingAudio.dropFirst(restoredCount) { unsent.append(chunk) }
    unsent.append(audioBuffer)
    audioBuffer = Data()
    pendingAudio.removeAll()
    pendingAudioBytes = 0
    let truncatedBytes = pendingAudioTruncatedBytes
    pendingAudioTruncatedBytes = 0
    pendingAudioReplayedBytes = 0
    unsettledReplayBatch = nil
    stopReplayPacerLocked()
    audioBufferLock.unlock()
    if truncatedBytes > 0 { reportReplay(replayedBytes: 0, truncatedBytes: truncatedBytes) }
    return unsent
  }

  /// Keep this session until its unsent tail is sent, then close it. The audio stays in
  /// memory, so it survives an outage but not quitting the app. It rejoins its own
  /// conversation, or a new one if the server has already finished that. Returns `false`,
  /// changing nothing, when there is no tail or the user it belongs to is not signed in.
  private func startTailDrain() -> Bool {
    guard longReconnectBuffer, let owner = sessionOwnerId, owner == signedInUserId() else { return false }
    audioBufferLock.lock()
    let needed = hasUnsentTailLocked
    if needed { queuePartialChunkLocked() }
    audioBufferLock.unlock()
    guard needed else { return false }
    // The recording is over: this session must not report errors or add text. Before the
    // send below, whose failure can report back at once.
    tailOwnerId = owner
    shouldReconnect = true
    onBackendSegments = nil
    onListenEvent = nil
    onError = nil
    if isConnected {
      sendWholeTail()
    } else if webSocketTask == nil {
      scheduleReconnect(after: 2)  // the last attempt may already have been spent
    }
    let deadline = Date(timeIntervalSinceNow: Self.tailDrainSeconds)
    let delivery = Task {  // holds this service until the tail is sent
      while tailCanBeSent {
        try? await Task.sleep(nanoseconds: Date() < deadline ? 50_000_000 : 1_000_000_000)
      }
      shouldReconnect = false
      reconnectTask?.cancel()
      reconnectTask = nil
      let lost = flushOrTakePendingAudio()
      if !lost.isEmpty {
        log("TranscriptionService: audio_unsent_on_terminal_stop bytes=\(lost.count)")
      }
      disconnect()
      tailClosed = true
    }
    tailDelivery = delivery
    // Not a race against `delivery.value`: awaiting a task cannot be cut short.
    tailDrain = Task {
      while !tailClosed, Date() < deadline { try? await Task.sleep(nanoseconds: 50_000_000) }
    }
    return true
  }

  /// There is still audio to send, and it may still be sent.
  private var tailCanBeSent: Bool {
    guard !tailRefused, tailOwnerId == signedInUserId() else { return false }
    audioBufferLock.lock()
    defer { audioBufferLock.unlock() }
    return hasUnsentTailLocked
  }

  /// Hand the socket everything at once. While an older socket's sends settle it stays
  /// queued, and the ordinary paced replay sends it.
  private func sendWholeTail() {
    audioBufferLock.lock()
    guard !awaitingStaleReplayLocked else {
      audioBufferLock.unlock()
      return
    }
    flushPendingAudioLocked(maxBytes: .max)  // releases audioBufferLock
  }

  /// Delay before the next reconnect, or `nil` when this session has no attempt left. A live
  /// session gives up after `maxReconnectAttempts` so its caller can fall back; a stopped one
  /// has no fallback and keeps trying, at most 10 minutes apart. Internal for unit tests.
  var nextReconnectDelay: TimeInterval? {
    guard shouldReconnect else { return nil }
    let backoff = pow(2.0, Double(reconnectAttempts + 1))
    if tailOwnerId != nil { return min(backoff, 600) }
    return reconnectAttempts < maxReconnectAttempts ? min(backoff, 32) : nil
  }

  func noteCloseCode(_ code: URLSessionWebSocketTask.CloseCode) {
    if tailOwnerId != nil, code == .policyViolation { tailRefused = true }
  }

  /// Queue PCM from a previous session ahead of this one's audio; it is sent first on
  /// the next open. No-op once connected or for empty data. Callable before `start()`.
  func enqueueReplayPrefix(_ data: Data) {
    guard !data.isEmpty else { return }
    audioBufferLock.lock()
    defer { audioBufferLock.unlock() }
    guard !isConnected else { return }
    // In frame-sized chunks: a single chunk could not be paced, and hitting the limit
    // would drop all of it at once.
    var rest = data[...]
    while !rest.isEmpty {
      let chunk = Data(rest.prefix(Self.pendingAudioFlushFrameBytes))
      rest = rest.dropFirst(chunk.count)
      appendPendingAudioLocked(chunk)
    }
  }

  /// Tell the live listen session why this recording is being closed before the
  /// socket is cancelled. The backend stamps this provenance onto the current
  /// conversation before durable finalization, so internal max-duration
  /// rotations cannot produce a notes-ready receipt.
  func markFinalizationReason(_ reason: String) {
    guard streamingMode == .conversation,
      isConnected,
      let webSocketTask,
      let data = try? JSONSerialization.data(withJSONObject: [
        "type": "finalization_reason",
        "reason": reason,
      ]),
      let message = String(data: data, encoding: .utf8)
    else { return }
    webSocketTask.send(.string(message)) { error in
      if let error {
        logError("TranscriptionService: Failed to send finalization reason", error: error)
      }
    }
  }

  /// Report foreground / live-transcript visibility for the backend's real-time
  /// demand measurement. Subscribed on every socket open, so reconnects re-send
  /// the current state; `@Published` replays it on subscription.
  @MainActor private func attachClientState() {
    clientStateSubscription = ListenClientState.shared.$snapshot
      .removeDuplicates()
      .sink { [weak self] snapshot in self?.sendClientState(snapshot) }
  }

  @MainActor private func detachClientState() {
    clientStateSubscription?.cancel()
    clientStateSubscription = nil
  }

  func notifySpeakerAssigned(personId: String, segmentIds: [String]) {
    guard streamingMode == .conversation,
      isConnected,
      let webSocketTask,
      let message = Self.speakerAssignedMessage(personId: personId, segmentIds: segmentIds)
    else { return }
    webSocketTask.send(.string(message)) { error in
      if let error {
        logError("TranscriptionService: Failed to send speaker assignment", error: error)
      }
    }
  }

  static func speakerAssignedMessage(personId: String, segmentIds: [String]) -> String? {
    guard
      let data = try? JSONSerialization.data(withJSONObject: [
        "type": "speaker_assigned",
        "person_id": personId,
        "segment_ids": segmentIds,
      ])
    else { return nil }
    return String(data: data, encoding: .utf8)
  }

  private func sendClientState(_ snapshot: ListenClientState.Snapshot) {
    guard streamingMode == .conversation,
      isConnected,
      let webSocketTask,
      let data = try? JSONSerialization.data(withJSONObject: snapshot.jsonObject),
      let message = String(data: data, encoding: .utf8)
    else { return }
    webSocketTask.send(.string(message)) { error in
      if let error {
        logError("TranscriptionService: Failed to send client state", error: error)
      }
    }
  }

  /// Send audio data to the backend (buffered for efficiency)
  func sendAudio(_ data: Data) {
    audioBufferLock.lock()
    guard isConnected, !awaitingStaleReplayLocked, !replayPacerRunning else {
      // Socket down, reconnecting, mid-replay, or waiting for an older socket's replay to
      // settle: keep the audio for replay instead of dropping or reordering it.
      if shouldReconnect || isConnected { deferAudioLocked(data) }
      audioBufferLock.unlock()
      return
    }
    audioBuffer.append(data)

    // Send when buffer is full enough
    if audioBuffer.count >= audioBufferSize {
      let chunk = audioBuffer
      audioBuffer = Data()
      let batch: ReplayBatch
      if let current = unsettledReplayBatch, current.generation == socketGeneration {
        batch = current
      } else {
        batch = ReplayBatch(generation: socketGeneration)
      }
      // WS-3: live sends share this socket generation's in-flight batch so a failed live
      // frame goes back ahead of later audio, and a replacement socket waits for older
      // in-flight sends to settle before flushing newer audio.
      if sendTrackedFrameLocked(chunk, batch: batch) {
        unsettledReplayBatch = batch
      } else if shouldReconnect {
        restoreReplayFrameLocked(chunk, batch: batch)
      }
    }
    audioBufferLock.unlock()
  }

  /// Queue `data` for replay on the next open. Caller holds `audioBufferLock`.
  private func deferAudioLocked(_ data: Data) {
    let isNewGap = pendingAudio.isEmpty
    // A partial live chunk from before the drop is older than `data`, so it goes first.
    let partial = audioBuffer
    audioBuffer = Data()
    for chunk in [partial, data] where !chunk.isEmpty { appendPendingAudioLocked(chunk) }
    if isNewGap {
      log("TranscriptionService: audio_deferred socket not connected, buffering PCM for replay")
    }
  }

  /// Append to the replay buffer, dropping and counting the oldest audio past the limit.
  /// Caller holds `audioBufferLock`.
  private func appendPendingAudioLocked(_ chunk: Data) {
    let expectedBytes = pendingAudioBytes + chunk.count
    RealtimeOmniService.appendBoundedAudio(
      chunk, to: &pendingAudio, bytes: &pendingAudioBytes, maxBytes: pendingAudioLimit)
    let dropped = expectedBytes - pendingAudioBytes
    guard dropped > 0 else { return }
    if pendingAudioTruncatedBytes == 0 {
      log("TranscriptionService: audio_truncated replay buffer full, dropping oldest PCM")
    }
    pendingAudioTruncatedBytes += dropped
  }

  /// Mark the socket open and replay deferred audio in order. Runs under
  /// `audioBufferLock` so no live chunk from `sendAudio` can be sent ahead of it.
  private func openAndFlushPendingAudio() {
    audioBufferLock.lock()
    isConnected = true
    socketGeneration += 1
    if awaitingStaleReplayLocked {
      // The previous socket's replay sends have not all reported back. Replaying now
      // would let a late failure land behind live audio, so the last of them flushes instead.
      log("TranscriptionService: audio_replay_waiting older socket replay still in flight")
      audioBufferLock.unlock()
      return
    }
    flushPendingAudioLocked()
  }

  /// Send the oldest `maxBytes` of `pendingAudio` on the current socket, pace out the rest,
  /// and report the replay once it is drained. `nil` sends the opening burst (everything,
  /// with the kill switch set). Caller holds `audioBufferLock`; this releases it.
  private func flushPendingAudioLocked(maxBytes: Int? = nil) {
    let budget = maxBytes ?? (longReconnectBuffer ? Self.replayBurstBytes : .max)
    var replayBytes = 0
    var replayCount = 0
    while replayBytes < budget, replayCount < pendingAudio.count {
      replayBytes += pendingAudio[replayCount].count
      replayCount += 1
    }
    let replay = Array(pendingAudio.prefix(replayCount))
    pendingAudio.removeFirst(replayCount)
    pendingAudioBytes -= replayBytes
    // One batch per socket, so a failed frame returns ahead of everything sent after it.
    let batch: ReplayBatch
    if let current = unsettledReplayBatch, current.generation == socketGeneration {
      batch = current
    } else {
      batch = ReplayBatch(generation: socketGeneration)
    }
    // A frame restored below goes ahead of what this pass left behind.
    let hasMore = !pendingAudio.isEmpty
    var frames: [Data] = []
    var frame = Data()
    for chunk in replay {
      if !frame.isEmpty, frame.count + chunk.count > Self.pendingAudioFlushFrameBytes {
        frames.append(frame)
        frame = Data()
      }
      frame.append(chunk)
    }
    if !frame.isEmpty { frames.append(frame) }
    for replayFrame in frames where !sendTrackedFrameLocked(replayFrame, batch: batch) {
      restoreReplayFrameLocked(replayFrame, batch: batch)
    }
    if !batch.inFlight.isEmpty { unsettledReplayBatch = batch }
    pendingAudioReplayedBytes += replayBytes
    if hasMore {
      startReplayPacerLocked()
      audioBufferLock.unlock()
      return
    }
    let replayedBytes = pendingAudioReplayedBytes
    let truncatedBytes = pendingAudioTruncatedBytes
    pendingAudioReplayedBytes = 0
    pendingAudioTruncatedBytes = 0
    stopReplayPacerLocked()
    audioBufferLock.unlock()
    reportReplay(replayedBytes: replayedBytes, truncatedBytes: truncatedBytes)
  }

  /// Keep draining `pendingAudio` until it is empty or the socket goes away. Live audio
  /// queues behind it meanwhile. Caller holds `audioBufferLock`.
  private func startReplayPacerLocked() {
    guard !replayPacerRunning else { return }
    replayPacerRunning = true
    #if DEBUG
      if replayPacerIsManualForTesting { return }
    #endif
    replayPacerTask = Task { [weak self] in
      repeat {
        try? await Task.sleep(nanoseconds: UInt64(Self.replayTickSeconds * 1_000_000_000))
      } while !Task.isCancelled && self?.sendNextPacedReplay() == true
    }
  }

  private func stopReplayPacerLocked() {
    replayPacerRunning = false
    replayPacerTask?.cancel()
    replayPacerTask = nil
  }

  /// One pacer tick. Returns whether to keep ticking. Internal for unit tests.
  func sendNextPacedReplay() -> Bool {
    audioBufferLock.lock()
    guard replayPacerRunning, isConnected, !pendingAudio.isEmpty else {
      // Drained, or the socket went away: the next open restarts the replay.
      stopReplayPacerLocked()
      audioBufferLock.unlock()
      return false
    }
    // Wait while an older socket's sends settle, or once a send on this one has failed:
    // that socket is about to be dropped.
    if awaitingStaleReplayLocked || (unsettledReplayBatch?.restoredCount ?? 0) > 0 {
      audioBufferLock.unlock()
      return true
    }
    flushPendingAudioLocked(maxBytes: Self.pendingAudioFlushFrameBytes)  // releases audioBufferLock
    return true
  }

  /// Log a finished replay, and count the ones that matter: longer than the opening burst,
  /// or with audio dropped at the limit.
  private func reportReplay(replayedBytes: Int, truncatedBytes: Int) {
    guard replayedBytes > 0 || truncatedBytes > 0 else { return }
    let bytesPerSecond = Double(sampleRate * 2)
    let replayedSeconds = Double(replayedBytes) / bytesPerSecond
    let truncatedSeconds = Double(truncatedBytes) / bytesPerSecond
    log(
      "TranscriptionService: audio_flushed replayed_bytes=\(replayedBytes) truncated_bytes=\(truncatedBytes) "
        + "truncated_gap_s=\(String(format: "%.1f", truncatedSeconds))")
    guard longReconnectBuffer,
      replayedBytes > Self.replayBurstBytes || truncatedBytes > 0
    else { return }
    DesktopDiagnosticsManager.shared.recordFallback(
      area: "stt_live_session",
      from: "live",
      to: truncatedBytes > 0 ? "none" : "replay",
      reason: truncatedBytes > 0 ? "buffer_full" : "offline",
      outcome: truncatedBytes > 0 ? .degraded : .recovered,
      extra: ["replayed_seconds": Int(replayedSeconds), "dropped_seconds": Int(truncatedSeconds.rounded(.up))])
  }

  /// Hand `frame` to the socket and track it in `batch` until its send reports back. Returns
  /// `false`, tracking nothing, when there is no socket. Caller holds `audioBufferLock`.
  private func sendTrackedFrameLocked(_ frame: Data, batch: ReplayBatch) -> Bool {
    let id = batch.add(frame)
    let dispatched = sendAudioChunk(frame) { [weak self] succeeded in
      self?.settleReplayFrame(frame, id: id, batch: batch, succeeded: succeeded)
    }
    if !dispatched { batch.remove(id) }
    return dispatched
  }

  /// A replay or live frame's send reported back. A failed frame is kept for the next
  /// replay. When the last in-flight frame of an older socket settles and a newer socket
  /// is already open, that socket's held audio is replayed now.
  private func settleReplayFrame(_ frame: Data, id: Int, batch: ReplayBatch, succeeded: Bool) {
    audioBufferLock.lock()
    guard unsettledReplayBatch === batch else {
      audioBufferLock.unlock()
      return
    }
    if !succeeded { restoreReplayFrameLocked(frame, batch: batch) }
    batch.remove(id)
    guard batch.inFlight.isEmpty else {
      audioBufferLock.unlock()
      return
    }
    unsettledReplayBatch = nil
    guard isConnected, batch.generation != socketGeneration else {
      audioBufferLock.unlock()
      return
    }
    flushPendingAudioLocked()
  }

  /// Put a failed replay frame back ahead of audio deferred after it. Caller holds `audioBufferLock`.
  private func restoreReplayFrameLocked(_ frame: Data, batch: ReplayBatch) {
    pendingAudio.insert(frame, at: min(batch.restoredCount, pendingAudio.count))
    batch.restoredCount += 1
    pendingAudioBytes += frame.count
    while pendingAudioBytes > pendingAudioLimit, pendingAudio.count > 1 {
      let dropped = pendingAudio.removeFirst()
      pendingAudioBytes -= dropped.count
      pendingAudioTruncatedBytes += dropped.count
      batch.restoredCount = max(0, batch.restoredCount - 1)
    }
  }

  /// Flush any remaining audio in the buffer
  private func flushAudioBuffer() {
    audioBufferLock.lock()
    let chunk = audioBuffer
    audioBuffer = Data()
    audioBufferLock.unlock()

    if !chunk.isEmpty {
      sendAudioChunk(chunk)
    }
  }

  /// Actually send an audio chunk to the backend. `onComplete` reports whether the send
  /// succeeded; it runs only when this returns `true` (the chunk was handed to the socket).
  /// A failure disconnects only the socket the chunk went out on.
  @discardableResult
  private func sendAudioChunk(_ data: Data, onComplete: (@Sendable (Bool) -> Void)? = nil) -> Bool {
    let generation = socketGeneration
    #if DEBUG
      if let sink = audioFrameSinkForTesting {
        guard isConnected else { return false }
        let succeeded = sink(data)
        sendCompletionQueueForTesting.async { [weak self] in
          onComplete?(succeeded)
          if !succeeded { self?.handleSendFailure(generation: generation) }
        }
        return true
      }
    #endif
    // onComplete never runs synchronously here: replay sends run under audioBufferLock.
    guard isConnected, let webSocketTask = webSocketTask else { return false }

    let message = URLSessionWebSocketTask.Message.data(data)
    webSocketTask.send(message) { [weak self] error in
      if let error = error {
        logError("TranscriptionService: Send error", error: error)
      }
      onComplete?(error == nil)
      if error != nil { self?.handleSendFailure(generation: generation) }
    }
    return true
  }

  /// A send failed. Only tear down the socket it was sent on: a late failure from a
  /// replaced socket must not disconnect its successor.
  private func handleSendFailure(generation: Int) {
    guard generation == socketGeneration else {
      log("TranscriptionService: ignoring send failure from a replaced socket")
      return
    }
    handleDisconnection()
  }

  /// Check if connected
  var connected: Bool {
    return isConnected
  }

  // MARK: - Private Methods (Connection)

  private func connect() {
    #if DEBUG
      if let hook = connectHookForTesting {
        hook()
        return
      }
    #endif
    // Test hook: simulate the cloud WS being unreachable (reconnects exhausted) to exercise
    // the on-device fallback. Toggle with `defaults write <bundle> forceCloudReconnectFail -bool true`.
    if UserDefaults.standard.bool(forKey: "forceCloudReconnectFail") {
      log("TranscriptionService: forceCloudReconnectFail set — simulating max reconnects reached")
      onError?(TranscriptionError.webSocketError("Max reconnect attempts reached"))
      return
    }
    // Always use Firebase auth for Python backend
    Task { [weak self] in
      guard let self = self else { return }
      do {
        let authService = await MainActor.run { AuthService.shared }
        let authHeader =
          if let owner = self.tailOwnerId {
            try await authService.getAuthHeader(
              forceRefresh: self.reconnectAttempts > 0, expectedUserId: owner)
          } else {
            try await authService.getAuthHeader(forceRefresh: self.reconnectAttempts > 0)
          }
        self.connectToBackend(authHeader: authHeader)
      } catch {
        logError("TranscriptionService: Failed to get auth token", error: error)
        if self.tailOwnerId != nil {
          self.cleanupAndReconnect()  // offline, most likely
          return
        }
        self.onError?(TranscriptionError.connectionFailed(error))
      }
    }
  }

  /// A meeting whose screenshots are on declares that this Mac runs the pre-notes screen-evidence
  /// pass (`MeetingScreenEvidencePass`). The backend persists it and then holds the meeting's notes,
  /// bounded, until that pass stamps its adjudication marker. Nothing else declares it: a session
  /// that will never run the pass must not make the server wait for evidence that cannot come.
  static func screenEvidenceQueryItems(
    role: MeetingConversationBoundaryPolicy.Role, screenshotsEnabled: Bool
  ) -> [URLQueryItem] {
    guard role == .meeting, screenshotsEnabled else { return [] }
    return [URLQueryItem(name: "screen_evidence", value: "enabled")]
  }

  /// The desktop detector owns meeting boundaries, including its quiet resume hold.
  /// Cover input-only sustain and the resume window with margin, while a dropped
  /// socket must not leave a backend conversation open for the four-hour maximum.
  /// Normal desktop socket close still finalizes immediately; ambient retains the 120s default.
  static func conversationLifetimeQueryItems(role: MeetingConversationBoundaryPolicy.Role) -> [URLQueryItem] {
    role == .meeting
      ? [URLQueryItem(name: "conversation_timeout", value: String(Int(MeetingDetectionTiming.conversationTimeout)))]
      : []
  }

  private func connectToBackend(authHeader: String) {
    let base = Self.pythonBackendBaseURL
      .replacingOccurrences(of: "https://", with: "wss://")
      .replacingOccurrences(of: "http://", with: "ws://")
    let wsBase = base.hasSuffix("/") ? String(base.dropLast()) : base

    // Select endpoint and query params based on streaming mode
    let path: String
    let queryItems: [URLQueryItem]

    switch streamingMode {
    case .conversation:
      // Full conversation pipeline with speech profiles, speaker assignment, memory events
      path = "/v4/listen"
      var items = [
        URLQueryItem(name: "language", value: language),
        URLQueryItem(name: "sample_rate", value: String(sampleRate)),
        URLQueryItem(name: "codec", value: encoding),
        URLQueryItem(name: "channels", value: String(channels)),
        URLQueryItem(name: "include_speech_profile", value: "true"),
        URLQueryItem(name: "source", value: "desktop"),
        URLQueryItem(name: "speaker_auto_assign", value: "enabled"),
      ]
      if let clientConversationId, !clientConversationId.isEmpty {
        items.append(URLQueryItem(name: "client_conversation_id", value: clientConversationId))
      }
      items.append(URLQueryItem(name: "conversation_role", value: conversationRole.rawValue))
      items += Self.conversationLifetimeQueryItems(role: conversationRole)
      items += Self.screenEvidenceQueryItems(
        role: conversationRole, screenshotsEnabled: MeetingNoteScreenshotsFeature.isEnabled)
      queryItems = items
    case .ptt:
      // PTT-only transcription — no conversation lifecycle
      path = "/v2/voice-message/transcribe-stream"
      var items = [
        URLQueryItem(name: "language", value: language),
        URLQueryItem(name: "sample_rate", value: String(sampleRate)),
        URLQueryItem(name: "codec", value: encoding),
        URLQueryItem(name: "channels", value: String(channels)),
      ]
      if !contextKeywords.isEmpty {
        items.append(URLQueryItem(name: "keywords", value: contextKeywords.joined(separator: ",")))
      }
      queryItems = items
    }

    guard var components = URLComponents(string: "\(wsBase)\(path)") else {
      log("TranscriptionService: Invalid URL base: \(wsBase)")
      onError?(TranscriptionError.connectionFailed(NSError(domain: "Invalid URL", code: -1)))
      return
    }

    components.queryItems = queryItems

    guard let url = components.url else {
      onError?(TranscriptionError.connectionFailed(NSError(domain: "Invalid URL", code: -1)))
      return
    }

    log("TranscriptionService: Connecting to \(url.absoluteString)")

    // Create URL request with authorization header
    var request = URLRequest(url: url)
    request.setValue(authHeader, forHTTPHeaderField: "Authorization")
    // Keep capture provenance on the WebSocket upgrade as well as regular
    // API requests. The backend stamps this onto the conversation, which
    // flows through evidence into canonical memory device filtering.
    request.setValue("macos", forHTTPHeaderField: "X-App-Platform")
    request.setValue(ClientDeviceService.shared.deviceIdHash, forHTTPHeaderField: "X-Device-Id-Hash")
    request.setValue(
      Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "unknown",
      forHTTPHeaderField: "X-App-Version"
    )

    // BYOK: attach user keys so the transcription backend can use the user's
    // Deepgram token for this session (and any downstream LLM calls).
    if let entry = APIKeyService.activeBYOKSnapshot[.deepgram] {
      request.setValue(entry.key, forHTTPHeaderField: BYOKProvider.deepgram.headerName)
    }
    if let provider = APIKeyService.selectedBYOKLLMProvider,
      let entry = APIKeyService.activeBYOKSnapshot[provider]
    {
      request.setValue(entry.key, forHTTPHeaderField: provider.headerName)
    }

    // Create URLSession and WebSocket task
    let configuration = URLSessionConfiguration.default
    configuration.timeoutIntervalForRequest = 30
    configuration.timeoutIntervalForResource = 0  // No resource timeout for long-lived WebSocket
    let delegate = WebSocketConnectionDelegate()
    let session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: nil)
    let task = session.webSocketTask(with: request)
    replaceConnection(session: session, task: task, delegate: delegate)

    delegate.onOpen = { [weak self, weak task] in
      guard let self,
        WebSocketConnectionAttempt.matches(task, current: self.webSocketTask)
      else { return }
      DispatchQueue.main.async { [weak self, weak task] in
        guard let self,
          WebSocketConnectionAttempt.matches(task, current: self.webSocketTask)
        else { return }
        self.handleWebSocketOpen()
      }
    }
    delegate.onClose = { [weak self, weak task] closeCode in
      guard let self,
        WebSocketConnectionAttempt.matches(task, current: self.webSocketTask)
      else { return }
      log("TranscriptionService: WebSocket closed with code \(closeCode.rawValue)")
      self.noteCloseCode(closeCode)
      if self.isConnected {
        self.handleDisconnection()
      } else if self.shouldReconnect {
        self.cleanupAndReconnect()
      }
    }

    // Start the connection
    task.resume()

    // Start receiving messages
    receiveMessage()

    // Connect timeout: if still not connected after 10s, force reconnect
    Task { [weak self, weak task] in
      try? await Task.sleep(nanoseconds: 10_000_000_000)
      guard let self,
        WebSocketConnectionAttempt.matches(task, current: self.webSocketTask),
        !self.isConnected,
        self.shouldReconnect
      else { return }
      log("TranscriptionService: Connect timeout (10s) — forcing reconnect")
      self.cleanupAndReconnect()
    }
  }

  /// Install a new connection attempt. A delegate-backed `URLSession` retains its delegate
  /// until it is invalidated, so any previous attempt's task and session are cancelled
  /// and invalidated here rather than overwritten and leaked.
  private func replaceConnection(
    session: URLSession, task: URLSessionWebSocketTask, delegate: WebSocketConnectionDelegate
  ) {
    webSocketTask?.cancel(with: .goingAway, reason: nil)
    urlSession?.invalidateAndCancel()
    webSocketDelegate = delegate
    urlSession = session
    webSocketTask = task
  }

  /// Schedule one reconnect after `delay`. Any reconnect still sleeping is cancelled first so
  /// overlapping disconnect paths cannot stack connects, and the sleeping task does not keep
  /// the service alive.
  private func scheduleReconnect(after backoff: TimeInterval) {
    reconnectTask?.cancel()
    #if DEBUG
      let delay = reconnectDelayOverrideForTesting ?? backoff
    #else
      let delay = backoff
    #endif
    reconnectTask = Task { [weak self] in
      try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
      guard !Task.isCancelled, let self, self.shouldReconnect else { return }
      self.connect()
    }
  }

  #if DEBUG
    var reconnectTaskForTesting: Task<Void, Never>? { reconnectTask }

    func testingReplaceConnection(
      session: URLSession, task: URLSessionWebSocketTask, delegate: WebSocketConnectionDelegate
    ) {
      replaceConnection(session: session, task: task, delegate: delegate)
    }
  #endif

  func handleWebSocketOpen() {
    guard !isConnected else { return }
    openAndFlushPendingAudio()
    connectedAt = Date()
    if !longReconnectBuffer { reconnectAttempts = 0 }
    lastDataReceivedAt = Date()
    log("TranscriptionService: WebSocket opened (handshake complete)")
    startWatchdog()
    if streamingMode == .conversation {
      MainActor.assumeIsolated { attachClientState() }
    }
    onConnected?()
  }

  /// Start watchdog to detect stale connections (WebSocket dies silently)
  private func startWatchdog() {
    watchdogTask?.cancel()
    watchdogTask = Task { [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(nanoseconds: UInt64(self?.watchdogInterval ?? 30.0) * 1_000_000_000)
        guard !Task.isCancelled, let self = self, self.isConnected else { break }

        if let lastData = self.lastDataReceivedAt,
          Date().timeIntervalSince(lastData) > self.staleThreshold
        {
          log(
            "TranscriptionService: Watchdog detected stale connection (no data for \(String(format: "%.0f", Date().timeIntervalSince(lastData)))s) - forcing reconnect"
          )
          self.handleDisconnection()
        }
      }
    }
  }

  private func disconnect() {
    isConnected = false
    Task { @MainActor [weak self] in self?.detachClientState() }
    watchdogTask?.cancel()
    watchdogTask = nil
    webSocketTask?.cancel(with: .normalClosure, reason: nil)
    webSocketTask = nil
    urlSession?.invalidateAndCancel()
    urlSession = nil
    webSocketDelegate = nil
    log("TranscriptionService: Disconnected")
    onDisconnected?()
  }

  func handleDisconnection() {
    guard isConnected else { return }

    isConnected = false
    Task { @MainActor [weak self] in self?.detachClientState() }
    watchdogTask?.cancel()
    watchdogTask = nil
    webSocketTask = nil
    urlSession?.invalidateAndCancel()
    urlSession = nil
    webSocketDelegate = nil
    onDisconnected?()

    if longReconnectBuffer, let connectedAt,
      Date().timeIntervalSince(connectedAt) >= Self.stableConnectionSeconds
    {
      reconnectAttempts = 0
    }
    connectedAt = nil

    // Attempt reconnection if enabled
    if let delay = nextReconnectDelay {
      reconnectAttempts += 1
      log("TranscriptionService: Reconnecting in \(delay)s (attempt \(reconnectAttempts))")

      scheduleReconnect(after: delay)
    } else if reconnectAttempts >= maxReconnectAttempts {
      log(
        "TranscriptionService: Max reconnect attempts reached "
          + "(failure_class=ws_reconnect_exhausted recovery_action=surface_error recovery_result=exhausted)")
      DesktopDiagnosticsManager.shared.recordTranscriptionWsReconnectExhausted(
        reconnectAttempts: reconnectAttempts,
        streamingMode: streamingMode.telemetryLabel
      )
      onError?(TranscriptionError.webSocketError("Max reconnect attempts reached"))
    }
  }

  /// Cleanup a failed/pending connection and schedule reconnect.
  /// Unlike handleDisconnection(), this works even when isConnected is false (pre-handshake failures).
  func cleanupAndReconnect() {
    isConnected = false
    webSocketTask?.cancel(with: .abnormalClosure, reason: nil)
    webSocketTask = nil
    urlSession?.invalidateAndCancel()
    urlSession = nil
    webSocketDelegate = nil

    guard let delay = nextReconnectDelay else {
      if reconnectAttempts >= maxReconnectAttempts {
        log(
          "TranscriptionService: Max reconnect attempts reached (pre-connect) "
            + "(failure_class=ws_reconnect_exhausted recovery_action=surface_error recovery_result=exhausted)")
        DesktopDiagnosticsManager.shared.recordTranscriptionWsReconnectExhausted(
          reconnectAttempts: reconnectAttempts,
          streamingMode: streamingMode.telemetryLabel
        )
        onError?(TranscriptionError.webSocketError("Max reconnect attempts reached"))
      }
      return
    }

    reconnectAttempts += 1
    log("TranscriptionService: Reconnecting in \(delay)s (attempt \(reconnectAttempts), pre-connect failure)")

    scheduleReconnect(after: delay)
  }

  private func receiveMessage() {
    webSocketTask?.receive { [weak self] result in
      guard let self = self else { return }

      switch result {
      case .success(let message):
        self.handleMessage(message)
        // Continue receiving
        self.receiveMessage()

      case .failure(let error):
        guard self.isConnected else { return }
        // The server's close frame, when there was one, is the only thing that
        // says *why* the socket went away; `handleDisconnection` drops the task
        // and its delegate, so it has to be read here or not at all.
        let task = self.webSocketTask
        if let task { self.noteCloseCode(task.closeCode) }
        let reason = task?.closeReason.flatMap { String(data: $0, encoding: .utf8) } ?? ""
        logError(
          "TranscriptionService: Receive error (closeCode=\(task?.closeCode.rawValue ?? -1)"
            + (reason.isEmpty ? ")" : " reason=\(reason))"),
          error: error)
        self.handleDisconnection()
      }
    }
  }

  private func handleMessage(_ message: URLSessionWebSocketTask.Message) {
    // Track that we received data (for watchdog stale detection)
    lastDataReceivedAt = Date()

    switch message {
    case .string(let text):
      parseBackendResponse(text)
    case .data(let data):
      if let text = String(data: data, encoding: .utf8) {
        parseBackendResponse(text)
      }
    @unknown default:
      break
    }
  }

  /// Parse response from Python backend transcription WebSocket.
  /// Message types:
  /// 1. JSON array = transcript segments (primary, from `/v2/voice-message/transcribe-stream`)
  /// 2. JSON object with "type" field = message event (from `/v4/listen` only, kept for compatibility)
  /// 3. Plain text "ping" = heartbeat (ignore)
  /// Visible to tests (`@testable import`) so ListenProtocolTests can drive real callback dispatch.
  func parseBackendResponse(_ text: String) {
    // Handle heartbeat ping
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed == "ping" {
      return
    }

    guard let data = text.data(using: .utf8) else { return }

    do {
      let json = try JSONSerialization.jsonObject(with: data)

      if json is [[String: Any]] {
        // JSON array = transcript segments
        let segments = try JSONDecoder().decode([BackendSegment].self, from: data)
        if !segments.isEmpty {
          if longReconnectBuffer { reconnectAttempts = 0 }
          onBackendSegments?(segments)
        }
      } else if let dict = json as? [String: Any], let type = dict["type"] as? String {
        // JSON object with "type" = message event
        let event = ListenEvent(type: type, raw: dict)
        onListenEvent?(event)
      }
    } catch {
      logError("TranscriptionService: Parse error", error: error)
    }
  }
}

final class WebSocketConnectionDelegate: NSObject, URLSessionWebSocketDelegate, @unchecked Sendable {
  var onOpen: (() -> Void)?
  var onClose: ((URLSessionWebSocketTask.CloseCode) -> Void)?

  func urlSession(
    _ session: URLSession,
    webSocketTask: URLSessionWebSocketTask,
    didOpenWithProtocol protocol: String?
  ) {
    onOpen?()
  }

  func urlSession(
    _ session: URLSession,
    webSocketTask: URLSessionWebSocketTask,
    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode,
    reason: Data?
  ) {
    onClose?(closeCode)
  }
}

enum WebSocketConnectionAttempt {
  static func matches(_ candidate: URLSessionWebSocketTask?, current: URLSessionWebSocketTask?) -> Bool {
    guard let candidate, let current else { return false }
    return candidate === current
  }
}

// MARK: - Batch (Pre-Recorded) Transcription (PTT only)

extension TranscriptionService {
  /// Transcribe a complete audio buffer using the Python backend `/v2/voice-message/transcribe`.
  /// Returns the transcript plus the provider/model selected by the backend.
  static func batchTranscribe(
    audioData: Data,
    language: String = "en",
    apiKey: String? = nil,
    contextKeywords: [String] = []
  ) async throws -> BatchTranscriptionResult {
    // Always use Firebase auth + Python backend
    let authService = await MainActor.run { AuthService.shared }
    let authHeader = try await authService.getAuthHeader()
    let baseURLString = "\(pythonBackendBaseURL)v2/voice-message/transcribe"

    guard var components = URLComponents(string: baseURLString) else {
      throw TranscriptionError.connectionFailed(NSError(domain: "Invalid backend URL", code: -1))
    }
    let sanitizedKeywords = sanitizedContextKeywords(contextKeywords)
    var queryItems = [
      URLQueryItem(name: "language", value: language),
      URLQueryItem(name: "sample_rate", value: "16000"),
      URLQueryItem(name: "encoding", value: "linear16"),
      URLQueryItem(name: "channels", value: "1"),
    ]
    if !sanitizedKeywords.isEmpty {
      queryItems.append(URLQueryItem(name: "keywords", value: sanitizedKeywords.joined(separator: ",")))
    }
    components.queryItems = queryItems

    guard let url = components.url else {
      throw TranscriptionError.connectionFailed(NSError(domain: "Invalid URL", code: -1))
    }

    var request = URLRequest(url: url)
    request.httpMethod = "POST"
    request.setValue(authHeader, forHTTPHeaderField: "Authorization")
    request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
    // Same provenance header the WebSocket upgrade sends (see connect):
    // without it the backend labels desktop PTT dictation journeys
    // client_platform=unknown on the voice_rest_pcm route.
    request.setValue("macos", forHTTPHeaderField: "X-App-Platform")
    if let entry = APIKeyService.activeBYOKSnapshot[.deepgram] {
      request.setValue(entry.key, forHTTPHeaderField: BYOKProvider.deepgram.headerName)
    }
    if let provider = APIKeyService.selectedBYOKLLMProvider,
      let entry = APIKeyService.activeBYOKSnapshot[provider]
    {
      request.setValue(entry.key, forHTTPHeaderField: provider.headerName)
    }
    request.httpBody = audioData

    log(
      "TranscriptionService: Batch transcribing \(audioData.count) bytes via Python backend, contextKeywords=\(sanitizedKeywords.count)"
    )

    let (data, response) = try await URLSession.shared.data(for: request)

    guard let httpResponse = response as? HTTPURLResponse, httpResponse.statusCode == 200 else {
      let statusCode = (response as? HTTPURLResponse)?.statusCode ?? -1
      let body = String(data: data, encoding: .utf8) ?? "no body"
      logError("TranscriptionService: Batch transcription failed with status \(statusCode): \(body)", error: nil)
      if statusCode == 413 {
        throw TranscriptionError.payloadTooLarge
      }
      throw TranscriptionError.invalidResponse
    }

    // Parse Python backend response, including the provider selected by routed STT.
    let json = try JSONDecoder().decode(PythonTranscribeResponse.self, from: data)
    let transcript = json.transcript.isEmpty ? nil : json.transcript
    let result = BatchTranscriptionResult(
      transcript: transcript,
      provider: json.stt_provider,
      model: json.stt_model)
    log(
      "TranscriptionService: Batch transcription result provider=\(result.provider ?? "unknown") "
        + "model=\(result.model ?? "unknown") transcriptCharacters=\(transcript?.count ?? 0)")
    return result
  }

}

/// Response model for Python backend `/v2/voice-message/transcribe` (batch PTT)
private struct PythonTranscribeResponse: Decodable {
  let transcript: String
  let language: String?
  let stt_provider: String?
  let stt_model: String?
}
