@preconcurrency import AVFoundation
import AppKit
import Foundation

/// Persists committed turns for one meeting. Every turn is written before any consumer
/// (coach, extractor, UI) hears about it, so a crash after a card never loses the turn
/// that produced it.
@MainActor
final class CoachTranscriptRecorder {
  let meetingId: String
  private let store: CoachStore
  private let onCommitted: @MainActor (CoachSegment) -> Void
  /// Recent turns per the shared echo policy: a system-audio copy replaces the mic's
  /// playback echo, keeping the existing segment ID so citations stay valid.
  private var recent: [SpeakerSegment] = []
  private(set) var failure: Error?

  init(meetingId: String, store: CoachStore, onCommitted: @escaping @MainActor (CoachSegment) -> Void) {
    self.meetingId = meetingId
    self.store = store
    self.onCommitted = onCommitted
  }

  func record(_ segments: [TranscriptionService.BackendSegment], channel: CoachChannel) {
    for segment in segments {
      let id = segment.id ?? UUID().uuidString
      let incoming = SpeakerSegment(
        segmentId: id, speaker: segment.speaker_id ?? 0, text: segment.text, start: segment.start,
        end: segment.end, isUser: channel == .microphone)
      do {
        switch LocalTranscriptionDuplicatePolicy.decision(for: incoming, existing: recent) {
        case .accept:
          let saved = try store.insertSegment(
            meetingId: meetingId, id: id, channel: channel, start: segment.start, end: segment.end,
            text: segment.text, kind: .speech)
          recent.append(incoming)
          if recent.count > 40 { recent.removeFirst(recent.count - 40) }
          onCommitted(saved)
        case .suppressIncoming:
          continue
        case .replaceExisting(let existingId):
          try store.replaceSegment(
            id: existingId, channel: channel, start: segment.start, end: segment.end, text: segment.text)
          if let index = recent.firstIndex(where: { $0.segmentId == existingId }) {
            var replacement = incoming
            replacement.segmentId = existingId
            recent[index] = replacement
          }
        }
      } catch {
        failure = error
      }
    }
  }

  func recordGap(channel: CoachChannel, start: Double, end: Double) {
    do {
      _ = try store.insertSegment(
        meetingId: meetingId, id: UUID().uuidString, channel: channel, start: start, end: end, text: "",
        kind: .gap)
    } catch {
      failure = error
    }
  }
}

/// Closes audio input synchronously from any thread. Capture callbacks check it per
/// chunk, so a pause or stop admits no audio after it returns.
final class CoachInputGate: @unchecked Sendable {
  private let lock = NSLock()
  private var open = false

  func set(_ isOpen: Bool) { lock.withLock { open = isOpen } }
  var isOpen: Bool { lock.withLock { open } }
}

enum CoachPauseReason: Equatable, Sendable {
  case user
  case sleep
  case screenLocked
  case inputChanged

  var message: String {
    switch self {
    case .user: "Paused."
    case .sleep: "Paused because the Mac went to sleep. Resume when you are ready."
    case .screenLocked: "Paused because the screen locked. Resume when you are ready."
    case .inputChanged: "Paused because the microphone changed. Resume to record from the new input."
    }
  }
}

enum CoachCapturePhase: Equatable {
  case recording
  case paused(CoachPauseReason)
  case stopped
}

enum CoachCaptureError: LocalizedError {
  case microphoneDenied
  case noSource
  case systemAudioUnavailable

  var errorDescription: String? {
    switch self {
    case .microphoneDenied: "Microphone access is off. Allow Omi Coach in System Settings > Privacy & Security."
    case .noSource: "Choose at least one audio source."
    case .systemAudioUnavailable: "System audio capture needs macOS 14.4 or later."
    }
  }
}

/// Owns the live sources of one session. Capture is never rearmed on its own: sleep,
/// lock, and input changes pause and wait for the user.
@MainActor
final class CoachCaptureSession {
  let meeting: CoachMeeting
  let recorder: CoachTranscriptRecorder
  private(set) var phase: CoachCapturePhase = .stopped
  var onPhaseChange: (@MainActor (CoachCapturePhase) -> Void)?

  private let transcriber: LocalTranscriptionService.WindowTranscriber
  private let language: STTLanguageCapability.Selection
  private let gate = CoachInputGate()
  private var mic: AudioCaptureService?
  private var system: AnyObject?
  private var micSTT: LocalTranscriptionService?
  private var systemSTT: LocalTranscriptionService?
  private var observers: [(NotificationCenter, NSObjectProtocol)] = []

  init(
    meeting: CoachMeeting, store: CoachStore, language: STTLanguageCapability.Selection,
    transcriber: @escaping LocalTranscriptionService.WindowTranscriber,
    onCommitted: @escaping @MainActor (CoachSegment) -> Void
  ) {
    self.meeting = meeting
    self.language = language
    self.transcriber = transcriber
    self.recorder = CoachTranscriptRecorder(meetingId: meeting.id, store: store, onCommitted: onCommitted)
  }

  static func microphoneAuthorized() async -> Bool {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: return true
    case .notDetermined: return await AVCaptureDevice.requestAccess(for: .audio)
    default: return false
    }
  }

  func start() async throws {
    guard meeting.usesMicrophone || meeting.usesSystemAudio else { throw CoachCaptureError.noSource }
    if meeting.usesMicrophone, !(await Self.microphoneAuthorized()) { throw CoachCaptureError.microphoneDenied }
    if meeting.usesSystemAudio {
      guard #available(macOS 14.4, *) else { throw CoachCaptureError.systemAudioUnavailable }
    }
    if meeting.usesMicrophone { micSTT = makeSTT(.microphone) }
    if meeting.usesSystemAudio { systemSTT = makeSTT(.system) }
    do {
      try await openSources()
    } catch {
      await stop()
      throw error
    }
    observeInterruptions()
    setPhase(.recording)
  }

  private func makeSTT(_ channel: CoachChannel) -> LocalTranscriptionService {
    let recorder = recorder
    let service = LocalTranscriptionService(
      language: language, isUser: channel == .microphone, transcribeWindow: transcriber,
      onPrivateWindowFailure: { start, end in recorder.recordGap(channel: channel, start: start, end: end) })
    service.start(onSegments: { segments in recorder.record(segments, channel: channel) })
    return service
  }

  private func openSources() async throws {
    let gate = gate
    gate.set(true)
    if let micSTT {
      let mic = AudioCaptureService()
      mic.onInputRouteChanged = { [weak self] in
        Task { @MainActor in await self?.pause(.inputChanged) }
      }
      self.mic = mic
      try await mic.startCapture(onAudioChunk: { data in
        if gate.isOpen { micSTT.appendAudio(data) }
      })
    }
    if let systemSTT, #available(macOS 14.4, *) {
      let system = SystemAudioCaptureService()
      self.system = system
      try await system.startCapture(onAudioChunk: { data in
        if gate.isOpen { systemSTT.appendAudio(data) }
      })
    }
  }

  /// Input is closed and both devices are physically released before this returns.
  private func closeSources() async {
    gate.set(false)
    if let mic {
      mic.stopCapture()
      await mic.waitForPhysicalStop()
    }
    if #available(macOS 14.4, *), let system = system as? SystemAudioCaptureService {
      system.stopCapture()
    }
    mic = nil
    system = nil
  }

  func pause(_ reason: CoachPauseReason) async {
    guard phase == .recording else { return }
    await closeSources()
    let now = Date()
    micSTT?.setCapturePaused(true, at: now)
    systemSTT?.setCapturePaused(true, at: now)
    setPhase(.paused(reason))
  }

  func resume() async throws {
    guard case .paused = phase else { return }
    let now = Date()
    micSTT?.setCapturePaused(false, at: now)
    systemSTT?.setCapturePaused(false, at: now)
    do {
      try await openSources()
    } catch {
      await closeSources()
      micSTT?.setCapturePaused(true, at: Date())
      systemSTT?.setCapturePaused(true, at: Date())
      throw error
    }
    setPhase(.recording)
  }

  /// Closes input, then transcribes the buffered tail. When this returns, every turn
  /// is persisted.
  func stop() async {
    removeObservers()
    await closeSources()
    await micSTT?.finish()
    await systemSTT?.finish()
    micSTT = nil
    systemSTT = nil
    setPhase(.stopped)
  }

  private func setPhase(_ phase: CoachCapturePhase) {
    self.phase = phase
    onPhaseChange?(phase)
  }

  private func observeInterruptions() {
    let workspace = NSWorkspace.shared.notificationCenter
    let sleep = workspace.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) {
      [weak self] _ in
      Task { @MainActor in await self?.pause(.sleep) }
    }
    let distributed = DistributedNotificationCenter.default()
    let lock = distributed.addObserver(
      forName: NSNotification.Name("com.apple.screenIsLocked"), object: nil, queue: .main
    ) { [weak self] _ in
      Task { @MainActor in await self?.pause(.screenLocked) }
    }
    observers = [(workspace, sleep), (distributed, lock)]
  }

  private func removeObservers() {
    for (center, token) in observers { center.removeObserver(token) }
    observers = []
  }
}
