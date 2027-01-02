// Root observable app state: onboarding, permissions (including system audio),
// capture mode, and the long-lived services the SwiftUI tree observes.
//
// Permission status is modeled explicitly (unknown/granted/denied/unsupported)
// rather than as booleans -- the unsupported case must hide a feature cleanly
// instead of merely disabling it, on every macOS version from the 14.0 floor.
@preconcurrency import AVFoundation
import Combine
@preconcurrency import ObjectiveC
import OmiSupport
import SwiftUI
@preconcurrency import UserNotifications

enum SystemAudioPermissionStatus: String {
  case unknown
  case granted
  case denied
  case unsupported

  /// Map a capture-start failure to an honest permission status. A TCC denial
  /// manifests as the tap failing to create or the device failing to start;
  /// format/converter/aggregate failures are provably NOT permission problems
  /// and must not claim a denial.
  @available(macOS 14.4, *)
  static func classify(captureError error: Error) -> SystemAudioPermissionStatus {
    guard let captureError = error as? SystemAudioCaptureService.SystemAudioCaptureError else {
      return .unknown
    }
    switch captureError {
    case .tapCreationFailed, .deviceStartFailed:
      return .denied
    case .aggregateDeviceFailed, .ioProcCreationFailed, .formatError, .converterCreationFailed:
      return .unknown
    case .unsupportedOS:
      return .unsupported
    }
  }
}

/// Translation from backend (e.g., Japanese speech translated to English)
struct SegmentTranslation: Identifiable {
  var id: String { lang }
  let lang: String
  let text: String
}

/// Speaker segment for diarized transcription
struct SpeakerSegment: Identifiable {
  /// Stable identity — uses backend segment ID when available, otherwise speaker + start time
  var id: String { segmentId ?? "\(speaker)-\(start)" }
  var segmentId: String?  // Backend-assigned UUID
  var speaker: Int
  var text: String
  var start: Double
  var end: Double
  var isUser: Bool = false
  var personId: String?  // Backend-assigned person ID from speaker identification
  var translations: [SegmentTranslation] = []
}

/// Result of finalizing a conversation
enum FinishConversationResult {
  case saved
  case discarded
  /// Another rotation already holds `conversationRotationInFlight`; this caller's
  /// finalize intent is covered by the in-flight rotation, so the result is not
  /// an error and must not tear down the session.
  case busy
  case error(String)
}

enum DesktopConversationMatchPolicy {
  /// Backend and local clocks can differ slightly around WebSocket close/reconnect.
  static let startedAtTolerance: TimeInterval = 10
  static let cloudReconciliationStatuses: [ConversationStatus] = [.inProgress, .processing, .completed]

  static func matchesDesktopConversation(
    startedAt conversationStartedAt: Date?,
    source: ConversationSource?,
    sessionStartedAt: Date
  ) -> Bool {
    guard let conversationStartedAt else { return false }
    guard source == .desktop else { return false }
    return abs(conversationStartedAt.timeIntervalSince(sessionStartedAt)) < startedAtTolerance
  }

  static func memoryEventMatchesFinishedSession(
    _ memory: [String: Any]?,
    sessionStartedAt: Date
  ) -> Bool {
    guard let memory else { return false }

    // Older backend lifecycle events may omit source; accept missing source for
    // compatibility, but reject an explicit non-desktop source.
    if let source = memory["source"] as? String, source != "desktop" {
      return false
    }

    guard let memoryStartedAt = parseMemoryEventDate(memory["started_at"] ?? memory["startedAt"]) else {
      return false
    }

    return abs(memoryStartedAt.timeIntervalSince(sessionStartedAt)) < startedAtTolerance
  }

  static func shouldBindConversationSession(
    incomingBackendId: String,
    expectedBackendId: String? = nil,
    activeBackendId: String?,
    ignoredRotatedBackendIds: Set<String>
  ) -> Bool {
    guard !incomingBackendId.isEmpty else { return false }
    if let expectedBackendId, !expectedBackendId.isEmpty, incomingBackendId != expectedBackendId {
      return false
    }
    if let activeBackendId, !activeBackendId.isEmpty {
      return incomingBackendId == activeBackendId
    }
    if ignoredRotatedBackendIds.contains(incomingBackendId) {
      return false
    }
    return true
  }

  /// Remember a newly observed rollover without allowing duplicate stale
  /// callbacks to evict a different guard entry.
  static func rememberingRotatedBackendId(
    _ backendId: String,
    activeBackendId: String?,
    ignoredRotatedBackendIds: Set<String>,
    maxCount: Int
  ) -> Set<String> {
    guard let activeBackendId,
      activeBackendId != backendId,
      !ignoredRotatedBackendIds.contains(backendId)
    else { return ignoredRotatedBackendIds }

    var updated = ignoredRotatedBackendIds
    if updated.count >= maxCount, let evicted = updated.first {
      updated.remove(evicted)
    }
    updated.insert(backendId)
    return updated
  }

  /// Identified listen sessions may only consume lifecycle events produced by
  /// their own recording. Older backend versions omit `recording_session_id`,
  /// so the matching conversation id remains the compatibility proof.
  static func lifecycleEventBelongsToRecording(
    memoryId: String,
    recordingSessionId: String?,
    expectedBackendId: String?
  ) -> Bool {
    guard let expectedBackendId, !expectedBackendId.isEmpty else { return true }
    guard memoryId == expectedBackendId else { return false }
    return recordingSessionId == nil || recordingSessionId == expectedBackendId
  }

  /// A completed backend event is telemetry-eligible only when it can be
  /// attributed to the local recording that just ended. Durable SQLite
  /// binding is intentionally not required: an exact client conversation id
  /// or the legacy source/timestamp proof is sufficient.
  static func acceptsCompletedLocalRecording(
    memoryId: String,
    memory: [String: Any]?,
    recordingSessionId: String?,
    expectedBackendId: String?,
    finishedRecordingStartTime: Date?
  ) -> Bool {
    guard !memoryId.isEmpty, memoryId != "?" else { return false }
    guard
      lifecycleEventBelongsToRecording(
        memoryId: memoryId,
        recordingSessionId: recordingSessionId,
        expectedBackendId: expectedBackendId
      )
    else {
      return false
    }

    if let expectedBackendId, !expectedBackendId.isEmpty {
      return memoryId == expectedBackendId
    }

    guard let finishedRecordingStartTime else { return false }
    return memoryEventMatchesFinishedSession(memory, sessionStartedAt: finishedRecordingStartTime)
  }

  static func matchingFinishedRecordingIndex(
    memoryId: String,
    memory: [String: Any]?,
    recordingSessionId: String?,
    pending: [FinishedRecordingEnvelope]
  ) -> Int? {
    pending.firstIndex { envelope in
      acceptsCompletedLocalRecording(
        memoryId: memoryId,
        memory: memory,
        recordingSessionId: recordingSessionId,
        expectedBackendId: envelope.clientConversationId,
        finishedRecordingStartTime: envelope.startedAt
      )
    }
  }

  /// Versioned lifecycle envelopes are an ordered protocol. A client only
  /// accepts a newer event for its own durable recording-session binding;
  /// omitted fields use the legacy compatibility path above.
  static func acceptsLifecycleEnvelope(
    recordingSessionId: String?,
    conversationId: String,
    lifecycleVersion: Int?,
    lifecyclePhase: String?,
    lifecycleSequence: Int?,
    expectedLifecyclePhase: String,
    expectedBackendId: String?,
    lastAcceptedSequence: Int?
  ) -> Bool {
    guard lifecycleVersion != nil || lifecycleSequence != nil else { return true }
    guard lifecycleVersion == 1,
      let recordingSessionId,
      !recordingSessionId.isEmpty,
      lifecyclePhase == expectedLifecyclePhase,
      let lifecycleSequence,
      lifecycleSequence >= 0
    else { return false }
    if let expectedBackendId, !expectedBackendId.isEmpty {
      guard recordingSessionId == expectedBackendId, conversationId == expectedBackendId else { return false }
    }
    guard let lastAcceptedSequence else { return true }
    return lifecycleSequence > lastAcceptedSequence
  }

  static func canCompleteBoundBackendConversation(
    id conversationId: String,
    boundBackendId: String,
    status: ConversationStatus,
    source: ConversationSource?
  ) -> Bool {
    conversationId == boundBackendId && source == .desktop && status != .inProgress
  }

  static func shouldFinalizeTimestampMatchedConversation(status: ConversationStatus) -> Bool {
    status == .inProgress
  }

  static func canCompleteTimestampMatchedConversation(
    status: ConversationStatus,
    source: ConversationSource?
  ) -> Bool {
    source == .desktop && status != .inProgress
  }

  static func canForceProcessBoundCloudSession(
    capturedBackendId: String?,
    persistedBackendId: String?
  ) -> Bool {
    guard let capturedBackendId, !capturedBackendId.isEmpty else { return false }
    return persistedBackendId == capturedBackendId
  }

  static func parseMemoryEventDate(_ value: Any?) -> Date? {
    if let date = value as? Date {
      return date
    }
    guard let string = value as? String else {
      return nil
    }

    return OmiISO8601.date(from: string)
  }
}

struct FinishedRecordingEnvelope: Equatable, Sendable {
  let sessionId: Int64?
  let clientConversationId: String?
  let startedAt: Date
  let source: ConversationSource
}

@MainActor
protocol DesktopAlertPresenting: AnyObject {
  func present(title: String, message: String, completion: (@MainActor () -> Void)?)
  /// Stop draining the alert queue until Omi is the active app again.
  ///
  /// Completions that hand the foreground to another app (System Settings)
  /// must call this *before* that hand-off. `NSWorkspace.open` can return
  /// while Omi is still active, so inferring a pause from the current shell
  /// window would drain the next alert and hide it behind Settings.
  func pauseQueueUntilAppActive()
}

@MainActor
extension DesktopAlertPresenting {
  func present(title: String, message: String) {
    present(title: title, message: message, completion: nil)
  }

  func pauseQueueUntilAppActive() {}
}

@MainActor
class AppState: ObservableObject {
  /// Weak reference to the current AppState instance, set on init.
  /// Used by background services (e.g. TranscriptionRetryService) to check recording state.
  static weak var current: AppState?

  @AppStorage("hasCompletedOnboarding") var hasCompletedOnboarding = false

  // Transcription state
  @Published var isTranscribing = false {
    didSet {
      // Preferred-mic reconnect must track live Listening even when Settings is closed (#10921).
      if isTranscribing {
        preferredMicrophoneReconnectMonitor.start(observing: self)
      } else {
        preferredMicrophoneReconnectMonitor.stop()
      }
      publishMeetingCaptureActivity()
    }
  }
  /// A terminal live-STT failure reported by `/v4/listen`. Audio capture can
  /// continue into the WAL while the transport reconnects, so this stays
  /// visible until the backend is ready or the active session is reset.
  @Published var transcriptionServiceError: String?
  /// Assigned in `init()` rather than here: the pinned Xcode 16.4 toolchain
  /// segfaults (signal 11 in `silgen emitStoredPropertyInitialization`) when
  /// lowering this existential-erasure default initializer, introduced with
  /// the presenter itself in d49f978512. Every desktop CI lane was red from
  /// that commit until this dodge; behavior is identical on both toolchains.
  var alertPresenter: any DesktopAlertPresenting
  /// Monotonically increasing counter — incremented for each recording start or stop request.
  /// Used to prevent asynchronous work from mutating a newer recording decision.
  var recordingGeneration: UInt64 = 0
  @Published var isSavingConversation = false
  /// True from the moment a capture stops until its conversation has been
  /// loaded into the list. Keeps the Live card's slot occupied so the meeting
  /// visibly lands as a row instead of vanishing and reappearing.
  @Published var isFinalizingCapture = false
  /// Follows visible processing rows to a terminal state (see the type).
  lazy var processingWatcher = ProcessingConversationWatcher.live(
    fetch: ProcessingConversationWatcher.fetchDetail,
    onResolved: { [weak self] refreshed in self?.conversationRepository.replace(refreshed) }
  )
  // currentTranscript is internal-only (not observed by views), so no @Published needed
  var currentTranscript: String = ""
  @Published var hasMicrophonePermission = false
  @Published var hasSystemAudioPermission = false
  @Published var systemAudioPermissionStatus: SystemAudioPermissionStatus = .unknown
  @Published var isSystemAudioSupported = false

  // Audio source (microphone or BLE device)
  @Published var audioSource: AudioSource = .microphone
  /// Tracks the source for the current recording (for API tagging)
  var currentConversationSource: ConversationSource = .desktop

  /// Guards against re-entering the silent-mic fallback path multiple times in a single session.
  /// The user-visible banner lives in `SilentMicNoticeMonitor.shared`.
  var silentMicFallbackInProgress: Bool = false

  // Audio levels moved to AudioLevelMonitor to avoid triggering global re-renders
  // Access via AudioLevelMonitor.shared.microphoneLevel / .systemLevel
  var microphoneAudioLevel: Float { AudioLevelMonitor.shared.microphoneLevel }
  var systemAudioLevel: Float { AudioLevelMonitor.shared.systemLevel }

  // Recording timer moved to RecordingTimer to avoid triggering global re-renders
  // Access via RecordingTimer.shared.duration
  var recordingDuration: TimeInterval { RecordingTimer.shared.duration }

  var hasActiveConversationFilters: Bool {
    showStarredOnly || selectedDateFilter != nil || selectedFolderId != nil || showDiscardedConversations
  }

  // Live speaker segments moved to LiveTranscriptMonitor to avoid triggering global re-renders
  // Access via LiveTranscriptMonitor.shared.segments
  var liveSpeakerSegments: [SpeakerSegment] { LiveTranscriptMonitor.shared.segments }

  // Conversation state
  @Published var conversations: [ServerConversation] = []
  @Published var isLoadingConversations: Bool = false
  @Published var conversationsError: String? = nil
  @Published var totalConversationsCount: Int? = nil  // Unfiltered total count for dashboard metrics.
  @Published var filteredConversationsCount: Int? = nil  // Count matching the active conversations filters.
  let conversationRepository = ConversationRepository()
  let conversationRestored = PassthroughSubject<ServerConversation, Never>()
  /// Sent once the server stored a change. Search results are a separate copy that the repository does not update.
  let conversationChanged = PassthroughSubject<(id: String, deleted: Bool), Never>()

  // Conversation filters
  @Published var showStarredOnly: Bool = false
  @Published var showDiscardedConversations: Bool = false
  @Published var selectedDateFilter: Date? = nil
  @Published var selectedFolderId: String? = nil

  // Folders
  @Published var folders: [Folder] = []
  @Published var isLoadingFolders: Bool = false

  // People (speaker voice profiles)
  @Published var people: [Person] = []
  var peopleById: [String: Person] {
    // Last-write-wins: the API can return duplicate person ids.
    Dictionary(lastWriteWins: people.map { ($0.id, $0) })
  }

  /// Maps live speaker IDs to person IDs during recording (cleared on finalize)
  @Published var liveSpeakerPersonMap: [Int: String] = [:]
  var liveManualSpeakerPersonMap: [Int: String] = [:]

  // Permission states for onboarding
  @Published var hasNotificationPermission = false
  @Published var notificationAuthorizationStatus: UNAuthorizationStatus = .notDetermined
  @Published var notificationAlertStyle: UNAlertStyle = .none  // .none, .banner, or .alert
  @Published var hasScreenRecordingPermission = false
  /// TCC state captured once at process launch. A grant that arrives while the
  /// app is running doesn't apply to this process until relaunch
  /// (see ScreenRecordingPermissionPolicy.needsRelaunchToApply).
  let screenRecordingGrantedAtLaunch = ScreenCaptureService.checkPermission()
  @Published var hasBluetoothPermission = false

  // Track last notification settings for change detection (avoid duplicate analytics)
  var lastNotificationAuthStatus: String?
  var lastNotificationAlertStyle: String?
  var lastNotificationSoundEnabled: Bool?
  var lastNotificationBadgeEnabled: Bool?
  var notificationPermissionRefreshGeneration = 0
  @Published var isScreenCaptureKitBroken = false  // Capture engine issue; not the source of permission truth
  @Published var isScreenRecordingStale = false  // Deprecated: no longer inferred from capture failures
  var screenRecordingGrantAttempts = 0  // Track how many times user clicked Grant without success
  @Published var hasAutomationPermission = false
  // Non-zero when check fails unexpectedly (e.g. -600 procNotFound).
  @Published var automationPermissionError: OSStatus = 0
  // Prevent concurrent checks (retry path has a 1s sleep).
  var isCheckingAutomationPermission = false
  /// In-flight guard for the accessibility probe, mirroring the automation one above.
  /// The probe is several `AXUIElementCopyAttributeValue` round trips against OTHER
  /// processes, and AX messaging to a hung app blocks for the full AX timeout (seconds).
  /// Without this, a repeating caller (onboarding polls once a second) stacks a fresh
  /// detached probe on every tick against an app that is not answering.
  var isCheckingAccessibilityPermission = false
  @Published var hasAccessibilityPermission = false
  // TCC says yes but AX calls actually fail (common after macOS updates/app re-signs).
  @Published var isAccessibilityBroken = false

  /// Token for the `com.apple.accessibility.api` observer, so the live permission refresh is
  /// installed exactly once. See `startAccessibilityChangeObserver()`.
  var accessibilityChangeObserver: NSObjectProtocol?
  @Published var hasFullDiskAccess = false

  /// Usage-limit popup state. Set by `triggerUsageLimitPopup(reason:)` when the
  /// user hits a free-tier cap (transcription minutes, monthly chat messages, etc).
  /// The popup is mounted as an overlay in `DesktopHomeView` and is closable.
  @Published var showUsageLimitPopup: Bool = false
  @Published var usageLimitReason: String = ""

  /// True once the backend has told us this desktop user is past their trial
  /// (e.g. via the `freemium_threshold_reached` listen-WS event). When true,
  /// every $-incurring toggle on the desktop client should refuse to enable
  /// and show the paywall popup instead. Stays sticky until the app restarts
  /// or the user successfully reactivates (chat-quota allows / paid plan).
  ///
  /// Mirrored to UserDefaults `desktop_isPaywalled` so non-AppState singletons
  /// (e.g. `ProactiveAssistantsPlugin`) can synchronously gate without holding
  /// an AppState reference.
  @Published var isPaywalled: Bool = false {
    didSet { UserDefaults.standard.set(isPaywalled, forKey: "desktop_isPaywalled") }
  }

  /// Trial metadata from `/v1/users/me/trial`. Updated every 60s.
  @Published var trialMetadata: TrialMetadataResponse?

  var trialRefreshTimer: Timer?

  /// Trigger the monthly-limit popup. Safe to call repeatedly — SwiftUI's
  /// `@Published` dedupes identical-value writes automatically.
  nonisolated(unsafe) let servicesCoordinator = AppServicesCoordinator()

  var audioCaptureService: AudioCaptureService? {
    get { servicesCoordinator.audioCaptureService }
    set { servicesCoordinator.audioCaptureService = newValue }
  }
  var transcriptionService: TranscriptionService? {
    get { servicesCoordinator.transcriptionService }
    set { servicesCoordinator.transcriptionService = newValue }
  }
  var systemAudioCaptureService: Any? {
    get { servicesCoordinator.systemAudioCaptureService }
    set { servicesCoordinator.systemAudioCaptureService = newValue }
  }
  var audioMixer: AudioMixer? {
    get { servicesCoordinator.audioMixer }
    set { servicesCoordinator.audioMixer = newValue }
  }
  var meetingDetector: MeetingDetector? {
    get { servicesCoordinator.meetingDetector }
    set { servicesCoordinator.meetingDetector = newValue }
  }
  /// Mutes the ambient mic contribution while a dictation app holds the microphone. Lives for
  /// one transcription session, alongside `meetingDetector`.
  var dictationMicSuppressionMonitor: DictationMicSuppressionMonitor? {
    get { servicesCoordinator.dictationMicSuppressionMonitor }
    set { servicesCoordinator.dictationMicSuppressionMonitor = newValue }
  }
  var captureGateInFlight = false
  var captureReconcilePending = false
  var pendingCoreAudioCaptureRecovery: CoreAudioCaptureRecoveryRequest?
  /// While ambient transcription is live, reapply a preferred mic when it reconnects (#10921).
  let preferredMicrophoneReconnectMonitor = PreferredMicrophoneReconnectMonitor()
  /// Session-owned recovery budget survives microphone driver replacement.
  var silentMicRecoveryAttempts = 0
  /// Restarts of a microphone driver that died / a system tap that stalled (SCA-8953).
  var microphoneCaptureDeathBudget = CaptureRestartBudget()
  var systemAudioTapStallBudget = CaptureRestartBudget()
  /// No microphone signal after bounded recovery; system audio can still be live.
  @Published var isMicrophoneSignalMissing = false
  var armedMicrophoneTransitionInFlight = false
  @Published var isWaitingForMicrophone = false
  let armedMicrophoneRecovery = ArmedMicrophoneRecoveryCoordinator()
  var silentMicDiagnosticLimit = SilentMicDiagnosticRateLimit()
  var lastCaptureWakeAt: Date?
  var lastCaptureUnlockAt: Date?
  var currentConversationRole: MeetingConversationBoundaryPolicy.Role = .ambient {
    didSet { publishMeetingCaptureActivity() }
  }
  /// A relaunch mid-meeting splits the call into two conversations; the updater defers on this.
  func publishMeetingCaptureActivity() {
    UpdateInstallActivity.setMeetingCaptureActive(
      isTranscribing && currentConversationRole == .meeting
        && (isLiveCapturing || meetingDetector?.resumeOffAt != nil))
  }
  var meetingDetectorMode: AssistantSettings.AudioRecordingMode?
  var meetingBoundaryInProgress = false
  var pendingMeetingState: Bool?
  var pendingMeetingEndedAt: Date?
  var meetingRelaunchChecked = false
  var meetingRelaunchCheckGeneration: UInt64?
  var meetingRelaunchCheckMode: AssistantSettings.AudioRecordingMode?
  /// True while `finishConversation` is rotating the logical conversation.
  /// Serializes ALL rotation callers — `handleMeetingObservation`'s boundary
  /// flag only covers detector edges; the deferred `.meetingEnded` finalizer,
  /// the BLE double-tap, and the Rewind "finish" action each bump
  /// `recordingGeneration`, and two overlapping rotations abort one another into
  /// `handleMeetingObservation`'s error path, which used to hard-stop the whole
  /// session (SCA-526).
  var conversationRotationInFlight = false
  /// Deferred preferred-mic reapply requested while the capture gate was
  /// mid-flight; consumed by the `reconcileCapture` tail.
  var pendingPreferredMicReapplyDeviceID: AudioDeviceID?
  var pendingPreferredMicReapplyDeviceName: String?
  /// Last in-place preferred-mic swap, for the reapply cooldown.
  var lastPreferredMicSwapAt: Date?
  /// Last `freemium_threshold_reached` admission stop. The 60s trial-metadata
  /// refresh must not clear a paywall flag an admission event just set — a
  /// disagreement between the two backend verdicts would otherwise loop
  /// capture stop/re-arm on every refresh tick (SCA-526).
  var lastPaywallAdmissionStopAt: Date?

  /// The input device a silent-mic fallback healed onto, held for the rest of the session.
  ///
  /// Without this the heal is undone by its own recovery: `handleSilentMicFallback` pins
  /// capture to the built-in mic, then the next watchdog trip rebuilds the CoreAudio stack
  /// with a plain `AudioCaptureService()`, which re-resolves the *system default* input —
  /// still the silent Bluetooth device. The two fight until the attempt cap is hit and the
  /// user gets an alert, then it starts over.
  var silentMicHealedDeviceID: AudioDeviceID?
  var meetingEndFinalizationInProgress = false
  @Published var isAwaitingMeeting = false {
    didSet { publishMeetingCaptureActivity() }
  }

  /// Audio is actually reaching STT — not merely that a transcription session is armed.
  ///
  /// Only Meetings keeps `isTranscribing` true while waiting for a call so capture can start
  /// instantly, and sets `isAwaitingMeeting` while the mic is paused. Live UI (the Conversations
  /// card, the expanded transcript, the top-bar mic dot) must follow this, not `isTranscribing`.
  var isLiveCapturing: Bool { isTranscribing && !isAwaitingMeeting && !isWaitingForMicrophone }

  var audioRecordingMode: AssistantSettings.AudioRecordingMode {
    AssistantSettings.shared.audioRecordingMode
  }

  /// A hidden developer override may suppress the system tap, but it cannot change the user's
  /// recording policy or whether the microphone/meeting gate runs.
  var shouldCaptureSystemAudio: Bool {
    !UserDefaults.standard.bool(forKey: .disableSystemAudioCapture)
      && !UserDefaults.standard.bool(forKey: .onboardingSystemAudioSkipped)
  }
  var localMicService: LocalTranscriptionService? {
    get { servicesCoordinator.localMicService }
    set { servicesCoordinator.localMicService = newValue }
  }
  var localSystemService: LocalTranscriptionService? {
    get { servicesCoordinator.localSystemService }
    set { servicesCoordinator.localSystemService = newValue }
  }
  var sttSession = STTSessionState()

  static let isAppleSilicon: Bool = {
    var value: Int32 = 0
    var size = MemoryLayout<Int32>.size
    if sysctlbyname("hw.optional.arm64", &value, &size, nil, 0) == 0 {
      return value == 1
    }
    return false
  }()

  var speakerSegments: [SpeakerSegment] = []
  let maxInMemorySegments = 200
  var totalSegmentCount = 0
  var totalWordCount = 0

  var recordingStartTime: Date?
  /// Published: the capture-source label renders this, and the preferred-mic
  /// resolution assigns it after `isTranscribing` has already published — a
  /// plain var would leave the UI showing the default device until unrelated
  /// state churned.
  @Published var recordingInputDeviceName: String?
  var maxRecordingTimer: Timer? {
    get { servicesCoordinator.maxRecordingTimer }
    set { servicesCoordinator.maxRecordingTimer = newValue }
  }
  let maxRecordingDuration: TimeInterval = 4 * 60 * 60
  var notificationHealthTimer: Timer? {
    get { servicesCoordinator.notificationHealthTimer }
    set { servicesCoordinator.notificationHealthTimer = newValue }
  }

  var currentSessionId: Int64?
  /// Privacy-bounded state of the armed ambient-capture attempt in flight
  /// (`CaptureAttemptOutcomeState`). Non-nil exactly between arming in
  /// `startTranscription` and terminalization in `clearTranscriptionState`.
  var captureAttempt: CaptureAttemptOutcomeState?
  /// Serializes segment persistence so a local duplicate replacement cannot race
  /// the original mic segment's upsert in SQLite.
  var transcriptPersistenceTail: Task<Void, Never>?
  /// Row writes of recordings that have stopped but are not finished yet. An
  /// account change waits for them (`quiesceCaptureForOwnerTransition`).
  var stopWrites: Task<Void, Never>?
  /// Segments that arrived before this recording's DB session existed. Local
  /// capture starts before the session row is written (the row waits on an
  /// off-main HAL lookup), so the opening words land here and are flushed to
  /// the session when it is bound, or by the stop that adopts it.
  var pendingSegmentsBeforeSession: [TranscriptionService.BackendSegment] = []
  /// The recording's DB session creation. Resolves to the created row id (nil
  /// when no row was written) so a stop can adopt a row that outlived it.
  var sessionCreationTask: Task<Int64?, Never>?
  /// Tests can exercise rotation without opening a microphone.
  var microphoneAuthorizationForTesting: AVAuthorizationStatus?
  /// Tests only: replaces the on-device re-arm (fresh Parakeet + CoreAudio
  /// rebuild) during conversation rotation, so a stop can land in that await.
  var localRotationRearmOverrideForTesting: (@MainActor () async -> Void)?
  /// Between two tries to cut a recording at the end of a login.
  var waitBeforeNextCut: @MainActor () async -> Void = { try? await Task.sleep(for: .milliseconds(100)) }
  /// True while a bridge-owned hermetic capture session is active (T2 E2E only).
  var automationCaptureTestSessionActive = false
  var currentBackendConversationId: String?
  /// The UUID created by desktop before opening an identified `/v4/listen` stream.
  /// In the current compatible protocol it is also the backend conversation id.
  var currentClientConversationId: String?
  var pendingBackendConversationId: String?
  /// Last accepted server event sequence per durable recording session. This
  /// is display state only; Firestore remains the authoritative sequence owner.
  var lifecycleSequenceByRecordingSession: [String: Int] = [:]
  static let maxLifecycleRecordingSessions = 32
  var ignoredRotatedBackendConversationIds: Set<String> = []
  static let maxIgnoredRotatedBackendConversationIds = 16
  var pendingFinishedRecordings: [FinishedRecordingEnvelope] = []
  static let maxPendingFinishedRecordings = 16

  var willTerminateObserver: NSObjectProtocol? {
    get { servicesCoordinator.willTerminateObserver }
    set { servicesCoordinator.willTerminateObserver = newValue }
  }
  var willSleepObserver: NSObjectProtocol? {
    get { servicesCoordinator.willSleepObserver }
    set { servicesCoordinator.willSleepObserver = newValue }
  }
  var didWakeObserver: NSObjectProtocol? {
    get { servicesCoordinator.didWakeObserver }
    set { servicesCoordinator.didWakeObserver = newValue }
  }
  var screenLockedObserver: NSObjectProtocol? {
    get { servicesCoordinator.screenLockedObserver }
    set { servicesCoordinator.screenLockedObserver = newValue }
  }
  var screenUnlockedObserver: NSObjectProtocol? {
    get { servicesCoordinator.screenUnlockedObserver }
    set { servicesCoordinator.screenUnlockedObserver = newValue }
  }
  var screenCapturePermissionLostObserver: NSObjectProtocol? {
    get { servicesCoordinator.screenCapturePermissionLostObserver }
    set { servicesCoordinator.screenCapturePermissionLostObserver = newValue }
  }
  var screenCaptureKitBrokenObserver: NSObjectProtocol? {
    get { servicesCoordinator.screenCaptureKitBrokenObserver }
    set { servicesCoordinator.screenCaptureKitBrokenObserver = newValue }
  }
  var audioRecordingModeObserver: NSObjectProtocol? {
    get { servicesCoordinator.audioRecordingModeObserver }
    set { servicesCoordinator.audioRecordingModeObserver = newValue }
  }
  var coreAudioCaptureRecoveryObserver: NSObjectProtocol? {
    get { servicesCoordinator.coreAudioCaptureRecoveryObserver }
    set { servicesCoordinator.coreAudioCaptureRecoveryObserver = newValue }
  }

  var wasTranscribingBeforeSleep = false
  var darkWakeRearmTask: Task<Void, Never>?
  var conversationRoleBeforeSleep: MeetingConversationBoundaryPolicy.Role = .ambient
  var lastScreenLockTime: Date?
  var lastScreenUnlockTime: Date?
  var buttonStreamTask: Task<Void, Never>? {
    get { servicesCoordinator.buttonStreamTask }
    set { servicesCoordinator.buttonStreamTask = newValue }
  }
  var bluetoothStateCancellable: AnyCancellable? {
    get { servicesCoordinator.bluetoothStateCancellable }
    set { servicesCoordinator.bluetoothStateCancellable = newValue }
  }

  nonisolated(unsafe) private var ownerChangeObserver: NSObjectProtocol?
  nonisolated(unsafe) private var loginEndObserver: NSObjectProtocol?

  /// Bumped on every in-place account switch. Owner-scoped loads capture it
  /// before awaiting and drop their result if it moved — a previous account's
  /// in-flight response must never repopulate state after the reset (the
  /// skip-while-non-empty reload guards would then pin the stale data).
  private(set) var ownerScopeGeneration: UInt64 = 0

  /// Clear account-owned conversation UI state on every account change. Capture
  /// has already been stopped by `quiesceCaptureForOwnerTransition` by the time
  /// `.runtimeOwnerDidChange` is posted; what is left here is presentation and
  /// the bookkeeping of recordings that belong to the previous account.
  func resetOwnerScopedContent() {
    ownerScopeGeneration &+= 1
    folders = []
    selectedFolderId = nil
    selectedDateFilter = nil
    showStarredOnly = false
    showDiscardedConversations = false
    totalConversationsCount = nil
    filteredConversationsCount = nil
    conversationsError = nil
    isLoadingConversations = false
    isLoadingFolders = false
    people = []
    isFinalizingCapture = false
    pendingFinishedRecordings = []
    lifecycleSequenceByRecordingSession = [:]
    pendingSegmentsBeforeSession = []
  }

  init() {
    alertPresenter = AppKitSheetAlertPresenter()
    // Fold any legacy PTT-only microphone choice into the shared preference before
    // anything reads it. Running this only from PTT routing meant a user who had picked a
    // PTT microphone saw "System Default" in Transcription — and was recorded by it —
    // until they happened to take a push-to-talk turn.
    ShortcutSettings.migratePTTMicrophoneChoiceIfNeeded()
    // Register as the current instance so background services can check recording state
    AppState.current = self
    ownerChangeObserver = NotificationCenter.default.addObserver(
      forName: .runtimeOwnerDidChange, object: nil, queue: nil
    ) { [weak self] _ in
      MainActor.assumeIsolated {
        self?.resetOwnerScopedContent()
      }
    }
    loginEndObserver = observeLoginEnd()
    conversationRepository.activeLocalCaptureIds = { [weak self] in
      guard let self, self.isLiveCapturing, self.currentSessionId != nil,
        let id = self.currentBackendConversationId, !id.isEmpty
      else { return [] }
      return [id]
    }
    conversationRepository.onSnapshot = { [weak self] snapshot in
      guard let self else { return }
      self.conversations = snapshot.conversations
      self.processingWatcher.sync(with: snapshot.conversations)
      self.isLoadingConversations = snapshot.isLoading
      self.conversationsError = snapshot.error
      if self.hasActiveConversationFilters {
        self.filteredConversationsCount = snapshot.count
      } else {
        self.totalConversationsCount = snapshot.count
        self.filteredConversationsCount = nil
      }
    }

    // Restore paywall flag from prior session so toggles + auto-restart respect
    // it before any backend call has a chance to refresh state — but never for
    // a BYOK user (all four keys configured) or a user whose cached plan is
    // paid. The paid-plan carve-out fixes a popup-on-launch bug for Neo
    // subscribers grandfathered onto desktop by #7513: their last session
    // pre-grandfather wrote isPaywalled=true; without this clear, the next
    // launch shows the monthly-limit popup until fetchTrialMetadata returns
    // (~1-2s) AND callers that read UserDefaults synchronously
    // (ProactiveAssistantsPlugin, isPaywalledEffective) keep blocking until
    // didSet writes the new value. Only basic-tier users have a legitimate
    // pre-fetch paywalled state to preserve.
    // Freemium: the desktop trial paywall is disabled by default
    // (backend paywall permanently off), so a stale cached
    // `desktop_isPaywalled=true` from a pre-freemium session must not gate
    // anything on launch. Previously basic-tier users trusted that cache and
    // flashed the "monthly limit" popup until fetchTrialMetadata refreshed
    // (~1-2s) — and synchronous readers (ProactiveAssistantsPlugin,
    // isPaywalledEffective) blocked for that whole window. Always start
    // non-paywalled and let the backend's trial metadata be authoritative:
    // fetchTrialMetadata re-sets isPaywalled only if the backend genuinely
    // reports trial_expired (it won't under freemium).
    self.isPaywalled = false
    // didSet doesn't fire from init, so flush UserDefaults explicitly for
    // singletons that read the key directly.
    UserDefaults.standard.set(false, forKey: "desktop_isPaywalled")

    // Load API key from environment or .env file
    loadEnvironment()

    // Setup lifecycle observers for saving conversations
    setupLifecycleObservers()

    // Wire up memory pressure callback so ResourceMonitor can trim transcript state
    ResourceMonitor.shared.onMemoryPressureTrimTranscript = { [weak self] in
      self?.trimTranscriptStateForMemoryPressure()
    }

    // Listen for screen capture permission loss notifications
    screenCapturePermissionLostObserver = NotificationCenter.default.addObserver(
      forName: .screenCapturePermissionLost,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        let granted = ScreenCaptureService.checkPermission()
        self?.hasScreenRecordingPermission = ScreenRecordingPermissionPolicy.uiPermissionGranted(
          tccGranted: granted)
        self?.isScreenCaptureKitBroken = false  // Not broken, just lost
        self?.isScreenRecordingStale = false
        log("AppState: Screen recording permission lost notification; TCC granted=\(granted)")
      }
    }

    // Listen for ScreenCaptureKit broken notifications (TCC granted but SCK declined)
    screenCaptureKitBrokenObserver = NotificationCenter.default.addObserver(
      forName: .screenCaptureKitBroken,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        let granted = ScreenCaptureService.checkPermission()
        self?.hasScreenRecordingPermission = ScreenRecordingPermissionPolicy.uiPermissionGranted(
          tccGranted: granted)
        self?.isScreenCaptureKitBroken = ScreenRecordingPermissionPolicy.shouldMarkCaptureKitBroken(
          tccGranted: granted)
        self?.isScreenRecordingStale = false
        log("AppState: ScreenCaptureKit broken notification; TCC granted=\(granted)")
      }
    }

    // Check if system audio capture is supported (macOS 14.4+)
    // Note: hasSystemAudioPermission stays false until actually tested during onboarding
    if #available(macOS 14.4, *) {
      isSystemAudioSupported = true
    }

    // Note: Bluetooth subscription is initialized lazily via initializeBluetoothIfNeeded()
    // to avoid triggering the permission dialog before the user reaches the Bluetooth step

    // Start periodic notification health check (every 30 min).
    // Detects when macOS silently revokes notification authorization. NOTE: this only
    // *observes* — it reads `UNUserNotificationCenter.notificationSettings` and updates
    // published state. It does NOT auto-repair (the repair path this comment used to
    // describe, `NotificationRegistrationRepair`, has no live caller), and it must not
    // be wired to one: the repair unregisters the app from LaunchServices and
    // re-requests authorization, which is not something to do on a timer.
    notificationHealthTimer = Timer.scheduledTimer(withTimeInterval: 30 * 60, repeats: true) {
      [weak self] _ in
      MainActor.assumeIsolated {
        self?.checkNotificationPermission()
      }
    }
  }

  /// Initialize Bluetooth manager and subscribe to state changes
  /// Call this only when the user reaches the Bluetooth onboarding step
  func initializeBluetoothIfNeeded() {
    guard bluetoothStateCancellable == nil else {
      log("Bluetooth already initialized, skipping")
      return
    }

    log("Initializing Bluetooth manager...")

    // Also initialize DeviceProvider's Bluetooth bindings
    DeviceProvider.shared.initializeBluetoothBindingsIfNeeded()

    // Subscribe to Bluetooth state changes for reactive permission updates
    bluetoothStateCancellable = BluetoothManager.shared.$bluetoothState
      .receive(on: DispatchQueue.main)
      .sink { [weak self] state in
        guard let self = self else { return }
        let oldValue = self.hasBluetoothPermission
        // poweredOn = ready to use, poweredOff = allowed but BT is off
        let newValue = state == .poweredOn || state == .poweredOff
        log(
          "BLUETOOTH_SUBSCRIPTION: state=\(BluetoothManager.shared.bluetoothStateDescription), stateRaw=\(state.rawValue), auth=\(BluetoothManager.shared.authorizationDescription), granted=\(newValue)"
        )
        if newValue != oldValue {
          log(
            "Bluetooth permission changed via subscription: \(oldValue) -> \(newValue), state=\(BluetoothManager.shared.bluetoothStateDescription)"
          )
          self.hasBluetoothPermission = newValue
        }
      }
  }

  /// A long drain can age a row past the abandoned-recording cutoff.
  private static var stopCounts: [String: Int] = [:]
  static var pendingCaptureStops: Set<String> { Set(stopCounts.keys) }

  // A stop, rotation and follow-up finish can overlap for the same attempt.
  static func beginStopWrite(_ attempt: String?) {
    if let attempt { stopCounts[attempt, default: 0] += 1 }
  }

  static func endStopWrite(_ attempt: String?) {
    guard let attempt, let count = stopCounts[attempt] else { return }
    stopCounts[attempt] = count > 1 ? count - 1 : nil
  }

  /// Detach the session and any local decoders before stopAudioCapture allows a new
  /// start. Only a stop that still owns the UI may feed the live transcript.
  func drainCapture(
    reason: TranscriptionFinalizationReason, stoppedAt: Date,
    onCurrent: (@MainActor (Int64?) -> Void)? = nil
  ) -> Task<Void, Never> {
    let owner = RewindDatabase.currentUserId
    let attempt = captureAttempt?.attemptId
    Self.beginStopWrite(attempt)
    let bound = currentSessionId
    currentSessionId = nil
    let creating = sessionCreationTask
    sessionCreationTask = nil
    let buffered = takeSegmentsBufferedBeforeSession()
    let previousWrites = transcriptPersistenceTail
    let local = sttSession.useLocalSTT
    let source: TranscriptionStorage.StopTail.Source =
      local ? .local : .cloud(clientId: currentClientConversationId, backendId: matchingBackendConversationId)
    let previousSegments = speakerSegments
    let assignments = liveManualSpeakerPersonMap
    let playback = FloatingBarVoicePlaybackService.shared.recentlySpokenWords
    let waitForModel = reason == .systemSleep || reason == .sessionEnded
    let mic = local ? localMicService?.retireForStop(waitForModel: waitForModel) : nil
    let system =
      local ? localSystemService?.retireForStop(waitForModel: waitForModel, recheckAfter: mic) : nil
    if local {
      localMicService = nil
      localSystemService = nil
    }
    let drain = RecordingOwnerScope.task {
      defer { Self.endStopWrite(attempt) }
      var session = bound
      if session == nil { session = await creating?.value }
      await previousWrites?.value
      let micSegments = await mic?.value ?? []
      let systemSegments = await system?.value ?? []
      guard owner == RewindDatabase.currentUserId else {
        if self.captureAttempt?.attemptId == attempt { onCurrent?(nil) }
        return
      }
      let incoming = micSegments + systemSegments
      var remaining: [TranscriptionService.BackendSegment]
      if let onCurrent, self.captureAttempt?.attemptId == attempt {
        if !incoming.isEmpty { self.handleBackendSegments(incoming) }
        _ = await self.adoptStoppedRecordingSession(
          sessionAtStop: session, bufferedSegments: buffered + self.takeSegmentsBufferedBeforeSession(), creation: nil)
        await self.flushTranscriptPersistence()
        if self.captureAttempt?.attemptId == attempt {
          // Do not yield between the identity check and clearing the old UI.
          onCurrent(owner == RewindDatabase.currentUserId ? session : nil)
          return
        }
        // The restart happened during persistence. Only the row transition remains.
        remaining = []
      } else if incoming.isEmpty {
        remaining = buffered
      } else {
        remaining =
          buffered
          + self.localStopSegments(
            incoming.sorted { $0.start < $1.start }, previous: previousSegments,
            assignments: assignments, playback: playback)
      }
      guard let session, let attempt, owner == RewindDatabase.currentUserId else { return }
      let tail = TranscriptionStorage.StopTail(owner: owner, attempt: attempt, segments: remaining, source: source)
      _ = await Self.finishStoppedSession(
        id: session, reason: reason, finishedAt: stoppedAt,
        finish: { id, reason, end in
          try await TranscriptionStorage.shared.finishSession(
            id: id, reason: reason, finishedAt: end, stopTail: tail)
        })
    }
    return trackStopWrites(drain)
  }

  @discardableResult
  func stopCaptureForSleep() async -> Task<Void, Never>? {
    stopCaptureWithoutFinalizing(reason: .systemSleep)
  }

  /// Stop now and leave the row queued in its own account's database; the retry
  /// service uploads it later.
  @discardableResult
  func stopCaptureWithoutFinalizing(reason: TranscriptionFinalizationReason) -> Task<Void, Never>? {
    guard isTranscribing else { return nil }
    // No suspension until the live state is clear. Wake can start a new
    // recording while the old row is still being created or written.
    recordingGeneration &+= 1
    let drain = drainCapture(reason: reason, stoppedAt: Date())
    // Unsent cloud PCM is dropped here, never handed to the wake restart (WS-1).
    let unsent = stopAudioCapture()
    if !unsent.isEmpty {
      log("Transcription: audio_unsent_on_terminal_stop bytes=\(unsent.count)")
    }
    clearTranscriptionState(
      finalizationReason: reason, runFinalizer: false, allowCloudForceProcess: false, finishSession: false)
    return drain
  }

  /// Setup observers for app quit and system sleep to finalize conversations
  private func setupLifecycleObservers() {
    ClientTelemetryFlags.installProductionRefresh()
    // App is about to quit
    willTerminateObserver = NotificationCenter.default.addObserver(
      forName: NSApplication.willTerminateNotification,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      ClientTelemetryTransport.scheduleBestEffortFlush()
      guard let self = self else { return }
      Task { @MainActor in
        if self.isTranscribing {
          log("App terminating - stopping transcription (backend handles conversation)")
          let sessionId = self.currentSessionId
          // Unsent cloud PCM is dropped here, never handed to the wake restart (WS-1).
          let unsent = self.stopAudioCapture()
          if !unsent.isEmpty {
            log("Transcription: audio_unsent_on_terminal_stop bytes=\(unsent.count)")
          }
          if let sessionId {
            try? await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .appTerminated)
          }
          self.clearTranscriptionState(
            finalizationReason: .appTerminated,
            runFinalizer: false,
            allowCloudForceProcess: false,
            finishSession: false
          )
        }
      }
    }

    // Computer is about to sleep
    willSleepObserver = NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.willSleepNotification,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      ClientTelemetryTransport.scheduleBestEffortFlush()
      guard let self = self else { return }
      Task { @MainActor in
        self.wasTranscribingBeforeSleep = self.isTranscribing
        if self.isTranscribing {
          log("Computer sleeping - stopping transcription (backend handles conversation)")
          self.conversationRoleBeforeSleep = self.currentConversationRole
          await self.stopCaptureForSleep()
        }
        self.armDarkWakeCaptureRearm()
      }
    }

    // Computer woke from sleep
    didWakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.didWakeNotification,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      log("System woke from sleep")
      NotificationCenter.default.post(name: .systemDidWake, object: nil)

      // Restart transcription if it was active before sleep
      Task { @MainActor in
        guard let self = self else { return }
        self.cancelDarkWakeCaptureRearm()
        self.lastCaptureWakeAt = Date()
        if self.wasTranscribingBeforeSleep && AssistantSettings.shared.audioRecordingMode != .off {
          log("System wake: Restarting transcription (was active before sleep)")
          // Brief delay to let audio subsystem settle after wake
          try? await Task.sleep(for: SleepCaptureRearmPolicy.audioSettleDelay)
          if self.claimSleepRestart(signal: .didWake) {
            self.startTranscription(
              conversationRole: self.conversationRoleBeforeSleep, userInitiated: false,
              launchContext: .wake)
          }
        } else {
          self.wasTranscribingBeforeSleep = false
        }
      }
    }

    // Screen locked (debounced - macOS sometimes fires multiple times)
    screenLockedObserver = DistributedNotificationCenter.default().addObserver(
      forName: NSNotification.Name("com.apple.screenIsLocked"),
      object: nil,
      queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        let now = Date()
        if let lastTime = self?.lastScreenLockTime, now.timeIntervalSince(lastTime) < 1.0 {
          return  // Ignore duplicate within 1 second
        }
        self?.lastScreenLockTime = now
        log("Screen locked")
        NotificationCenter.default.post(name: .screenDidLock, object: nil)
      }
    }

    // Screen unlocked (debounced - macOS sometimes fires multiple times)
    screenUnlockedObserver = DistributedNotificationCenter.default().addObserver(
      forName: NSNotification.Name("com.apple.screenIsUnlocked"),
      object: nil,
      queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        let now = Date()
        if let lastTime = self?.lastScreenUnlockTime, now.timeIntervalSince(lastTime) < 1.0 {
          return  // Ignore duplicate within 1 second
        }
        self?.lastScreenUnlockTime = now
        self?.lastCaptureUnlockAt = now
        log("Screen unlocked")
        NotificationCenter.default.post(name: .screenDidUnlock, object: nil)
      }
    }

    // One preference owns both intent and meeting gating. Apply every change live so no stale
    // boolean or secondary picker can disagree with the selected mode.
    audioRecordingModeObserver = NotificationCenter.default.addObserver(
      forName: .audioRecordingModeDidChange,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        guard let self else { return }
        switch AssistantSettings.shared.audioRecordingMode {
        case .off:
          self.stopTranscription(finalizationReason: .recordingDisabled)
        case .always, .onlyMeetings:
          if self.isTranscribing {
            await self.reconcileCapture()
          } else {
            self.startTranscription(userInitiated: false)
          }
        }
      }
    }

    coreAudioCaptureRecoveryObserver = NotificationCenter.default.addObserver(
      forName: .coreAudioCaptureRecoveryRequested,
      object: nil,
      queue: .main
    ) { [weak self] note in
      let reason = note.userInfo?["reason"] as? String ?? "unspecified"
      Task { @MainActor in
        await self?.rebuildCoreAudioCaptureStack(reason: reason)
      }
    }
  }

  deinit {
    servicesCoordinator.removeLifecycleObservers()
    if let ownerChangeObserver {
      NotificationCenter.default.removeObserver(ownerChangeObserver)
    }
    if let loginEndObserver {
      NotificationCenter.default.removeObserver(loginEndObserver)
    }
  }
}

extension Notification.Name {
  static let resetOnboardingRequested = Notification.Name("resetOnboardingRequested")
  /// Posted by the onboarding arrow-key monitor with a "targetStep" Int in
  /// userInfo. The mounted OnboardingView applies it to its live @AppStorage —
  /// the monitor closure must not mutate its own captured copy (writes there
  /// never reach UserDefaults or the UI on all macOS versions).
  static let onboardingStepNavigationRequested = Notification.Name(
    "onboardingStepNavigationRequested")
  /// Automation bridge → onboarding screen-demo step: open the three-doors page (same code path as
  /// the step's "Open the doors" button), so agents can exercise the demo without the cursor.
  static let onboardingOpenDoorsRequested = Notification.Name("onboardingOpenDoorsRequested")
  /// The three-doors page finished and handed the user back to Omi via the app URL scheme.
  static let onboardingDoorsCompleted = Notification.Name("onboardingDoorsCompleted")
  /// Posted when the system wakes from sleep
  static let systemDidWake = Notification.Name("systemDidWake")
  /// Posted when the screen is locked
  static let screenDidLock = Notification.Name("screenDidLock")
  /// Posted when the screen is unlocked
  static let screenDidUnlock = Notification.Name("screenDidUnlock")
  /// Posted when screen capture permission is detected as lost
  static let screenCapturePermissionLost = Notification.Name("screenCapturePermissionLost")
  /// Posted when ScreenCaptureKit is broken (TCC granted but SCK declined)
  static let screenCaptureKitBroken = Notification.Name("screenCaptureKitBroken")
  /// Posted to show the "Try asking" popup centered over the full window
  static let showTryAskingPopup = Notification.Name("showTryAskingPopup")
  /// Posted (automation bridge) to select a case in the first-use popup. userInfo["id"] = FirstUseCase id.
  static let firstUsePopupSelect = Notification.Name("firstUsePopupSelect")
  /// Posted (automation bridge) to press "Try it now" in the first-use popup.
  static let firstUsePopupTry = Notification.Name("firstUsePopupTry")
  /// Posted (automation bridge) to open the inline chat on the redesigned Home
  static let homeStageOpenChat = Notification.Name("homeStageOpenChat")
  /// Posted (automation bridge) to toggle the Connect tray on the redesigned Home
  static let homeStageToggleConnect = Notification.Name("homeStageToggleConnect")
  /// Posted (automation bridge) to collapse the redesigned Home back to the hub
  static let homeStageClose = Notification.Name("homeStageClose")
  /// Posted (automation bridge) to send a query through the Home ask bar. userInfo["query"] = text.
  static let homeStageAsk = Notification.Name("homeStageAsk")
  /// Posted (automation bridge) to stage a file in the Home ask bar. userInfo["path"] = file path.
  static let homeStageAttach = Notification.Name("homeStageAttach")
  /// Posted to show the over-usage-limit popup. userInfo["reason"] = "transcription" | "chat" | "floating_bar".
  static let showUsageLimitPopup = Notification.Name("showUsageLimitPopup")
  /// Posted to navigate to Rewind settings
  static let navigateToRewindSettings = Notification.Name("navigateToRewindSettings")
  /// Posted to navigate to Rewind page (global hotkey: Cmd+Option+R)
  static let navigateToRewind = Notification.Name("navigateToRewind")
  /// Posted to navigate to Rewind page with notes panel expanded
  static let navigateToRewindNotes = Notification.Name("navigateToRewindNotes")
  /// Posted to expand the transcript/notes panel on the Rewind page
  static let expandRewindTranscript = Notification.Name("expandRewindTranscript")
  /// Posted to navigate to Device settings
  static let navigateToDeviceSettings = Notification.Name("navigateToDeviceSettings")
  /// Posted to navigate to Task Assistant settings (Developer Settings)
  static let navigateToTaskSettings = Notification.Name("navigateToTaskSettings")
  /// Posted to navigate to Ask Omi Floating Bar settings
  static let navigateToFloatingBarSettings = Notification.Name("navigateToFloatingBarSettings")
  /// Posted to navigate to AI Chat settings
  static let navigateToAIChatSettings = Notification.Name("navigateToAIChatSettings")
  static let navigateToPlanSettings = Notification.Name("navigateToPlanSettings")
  /// Posted when a new Rewind frame is captured (for live frame count updates)
  static let rewindFrameCaptured = Notification.Name("rewindFrameCaptured")
  /// Posted when Rewind page finishes loading initial data
  static let rewindPageDidLoad = Notification.Name("rewindPageDidLoad")
  /// Posted when Conversations page finishes loading initial data
  static let conversationsPageDidLoad = Notification.Name("conversationsPageDidLoad")
  /// Posted when Tasks page finishes loading initial data
  static let tasksPageDidLoad = Notification.Name("tasksPageDidLoad")
  /// Posted when Apps page finishes loading initial data
  static let appsPageDidLoad = Notification.Name("appsPageDidLoad")
  /// Posted when a goal is auto-created by GoalGenerationService
  static let goalAutoCreated = Notification.Name("goalAutoCreated")
  /// Posted when a goal is completed (current_value >= target_value)
  static let goalCompleted = Notification.Name("goalCompleted")
  /// Posted to navigate to AI Chat page
  static let navigateToChat = Notification.Name("navigateToChat")
  static let navigateToTasks = Notification.Name("navigateToTasks")
  /// Posted by keyboard shortcuts to navigate sidebar. userInfo: ["rawValue": Int]
  static let navigateToSidebarItem = Notification.Name("navigateToSidebarItem")
  /// Posted by Cmd+R to refresh all data (conversations, chat, tasks, memories)
  static let refreshAllData = Notification.Name("refreshAllData")
  /// Posted after a conversation is deleted so dependent views can prune local state.
  static let conversationDeleted = Notification.Name("conversationDeleted")
  /// Posted by the local desktop automation bridge to request semantic navigation.
  static let desktopAutomationNavigateRequested = Notification.Name(
    "desktopAutomationNavigateRequested")
  /// Posted by the local desktop automation bridge to open a specific conversation detail.
  /// Submits the meeting-summary card's Share field with the address in the
  /// notification object, driving the same handler the Send button calls.
  static let meetingSummaryShareSubmit = Notification.Name("meetingSummaryShareSubmit")

  /// Opens the meeting-summary card's Share address field. Posted by the
  /// automation bridge so the field can be exercised without a cursor.
  static let meetingSummaryShareBeginAddressing = Notification.Name(
    "meetingSummaryShareBeginAddressing")

  static let desktopAutomationOpenConversationRequested = Notification.Name(
    "desktopAutomationOpenConversationRequested")
  static let desktopAutomationSetConversationsSearchRequested = Notification.Name(
    "desktopAutomationSetConversationsSearchRequested")
  /// Posted by the local desktop automation bridge to expand the transcript drawer.
  static let desktopAutomationShowConversationTranscriptRequested = Notification.Name(
    "desktopAutomationShowConversationTranscriptRequested")
  /// Posted when file indexing completes (userInfo: ["totalFiles": Int])
  static let fileIndexingComplete = Notification.Name("fileIndexingComplete")
  /// Posted from menu bar to toggle transcription (userInfo: ["enabled": Bool])
}
