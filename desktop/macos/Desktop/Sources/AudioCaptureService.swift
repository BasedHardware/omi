@preconcurrency import AVFoundation
@preconcurrency import CoreAudio
import Foundation

/// Service for capturing microphone audio as 16-bit PCM at 16kHz
/// Uses CoreAudio IOProc directly on the default input device to avoid
/// AVAudioEngine's implicit aggregate device creation, which degrades
/// system audio output quality (especially Bluetooth A2DP → SCO switch).
class AudioCaptureService: @unchecked Sendable {

  // MARK: - Types

  /// A currently available CoreAudio input device. `uid` stays stable when
  /// CoreAudio assigns a different numeric device ID after reconnecting it.
  struct InputDevice: Hashable {
    let id: AudioDeviceID
    let uid: String
    let name: String
  }

  /// Callback for receiving audio chunks
  typealias AudioChunkHandler = @Sendable (Data) -> Void

  /// Callback for receiving audio levels (0.0 - 1.0)
  typealias AudioLevelHandler = @Sendable (Float) -> Void

  enum SilentMicRecoveryAction {
    case fallbackToBuiltIn
    case rebuildCoreAudioStack
  }

  struct SilentMicDetection {
    let deviceID: AudioDeviceID
    let deviceDescription: String
    let consecutiveSilentWindows: Int
    let isBluetoothTransport: Bool
    let framesReceived: Int
    let peak: Int16
    let secondsToFirstFrame: TimeInterval?

    var suggestedAction: SilentMicRecoveryAction {
      isBluetoothTransport ? .fallbackToBuiltIn : .rebuildCoreAudioStack
    }

    var reason: String {
      "silent input on \(deviceDescription) after \(consecutiveSilentWindows) windows"
    }
  }

  enum AudioCaptureError: LocalizedError {
    case noInputAvailable
    case engineStartFailed(Error)
    case permissionDenied
    case converterCreationFailed

    var errorDescription: String? {
      switch self {
      case .noInputAvailable:
        return "No audio input device available"
      case .engineStartFailed(let error):
        return "Failed to start audio engine: \(error.localizedDescription)"
      case .permissionDenied:
        return "Microphone permission denied"
      case .converterCreationFailed:
        return "Failed to create audio converter"
      }
    }
  }

  // MARK: - Properties

  private var deviceID: AudioDeviceID = kAudioObjectUnknown
  // Resolved on audioQueue before AudioDeviceStart, never through HAL while
  // holding the watchdog lock or running an IOProc. A HAL/watchdog lock inversion
  // can otherwise freeze both the main thread and the microphone callback.
  private var captureDeviceIsBuiltIn = false
  private var captureDeviceIsBluetooth = false
  private var ioProcID: AudioDeviceIOProcID?
  private var defaultDeviceListenerBlock: AudioObjectPropertyListenerBlock?
  private var deviceFormatListenerBlock: AudioObjectPropertyListenerBlock?
  private var isCapturing = false
  /// When the current reconfiguration episode began, on a monotonic clock; nil when not
  /// reconfiguring. Deliberately not `Date`: this is a budget, and a wall clock can be
  /// stepped by NTP or by the user mid-episode, which would either cut the retries short
  /// or run them long. `DispatchTime` cannot move backwards.
  private var reconfigurationStartedAt: DispatchTime?
  private var isTrackingOverrideDevice = false

  /// Optional explicit device to open instead of the system default input.
  /// Used by the silent-mic fallback path to bind directly to the built-in mic.
  private let overrideDeviceID: AudioDeviceID?

  /// True when this service was built to pin capture to an explicit device.
  var hasOverrideDevice: Bool { overrideDeviceID != nil }

  /// CoreAudio device currently opened by this service (for preferred-mic reconnect).
  var activeDeviceID: AudioDeviceID { deviceID }

  /// Default initializer — opens the system default input device.
  init() {
    self.overrideDeviceID = nil
  }

  /// Initializer that binds to an explicit CoreAudio device (e.g. built-in mic after
  /// a silent-mic fallback). Pass `kAudioObjectUnknown` to disable the override.
  init(overrideDeviceID: AudioDeviceID) {
    self.overrideDeviceID = (overrideDeviceID == kAudioObjectUnknown) ? nil : overrideDeviceID
  }

  private var onAudioChunk: AudioChunkHandler?
  private var onAudioLevel: AudioLevelHandler?

  /// Called when the mic has been alive-but-silent for `silentMicWindowThreshold`
  /// windows. By default this is limited to Bluetooth inputs, where macOS can feed
  /// zeros during A2DP/HFP profile conflicts. PTT enables all-transport detection so
  /// it can recover a stale HAL route that reports the built-in mic but still returns
  /// silence. The watchdog re-arms after each fire (see `evaluateSilentMicWindow`), so a
  /// single capture session can recover from more than one silent episode.
  var onSilentMicDetected: (@Sendable (SilentMicDetection) -> Void)?
  /// One notification when real PCM returns after a watchdog trip, including
  /// after its recovery budget is exhausted. No per-buffer main-actor traffic.
  var onLiveMicRecovered: (@Sendable () -> Void)?
  var detectSilentMicOnAnyTransport = false
  /// Fires (once per change) when the HAL reports a device/format/route change
  /// during an active capture — a known precursor of silent capture (headset
  /// plug/unplug, Bluetooth profile flip, default-input switch). Carries no
  /// device identity; owners record only a boolean "route changed" flag.
  var onInputRouteChanged: (@Sendable () -> Void)?
  /// Fires once, on the main queue, when reconfiguration concedes the device is gone and
  /// this service stops capturing on its own. Without it the owner kept `isTranscribing`
  /// true over a dead microphone for the rest of the session (SCA-8953).
  /// Locked: the owner assigns it on main while the give-up path reads it on audioQueue.
  var onCaptureDied: (@Sendable () -> Void)? {
    get { captureDiedLock.withLock { captureDiedHandler } }
    set { captureDiedLock.withLock { captureDiedHandler = newValue } }
  }
  private let captureDiedLock = NSLock()
  private var captureDiedHandler: (@Sendable () -> Void)?

  /// Human-readable description of the capture device currently in use — for
  /// diagnostics (which mic a turn was recorded from).
  var currentDeviceDescription: String {
    captureDeviceIsBuiltIn ? "built-in id=\(deviceID)" : "id=\(deviceID)"
  }
  /// Whether the active capture device is on a Bluetooth transport (A2DP/HFP),
  /// the known profile-conflict case that feeds zeros. Exposed so the PTT
  /// lifecycle route classification can label Bluetooth without logging the
  /// device name. Derives from CoreAudio transport type, not the redacted
  /// `currentDeviceDescription` string.
  var isCurrentDeviceBluetoothTransport: Bool {
    captureDeviceIsBluetooth
  }

  /// Bind metadata while the old IOProc is quiescent and before the new one
  /// starts. Quiet-window classification is then a pure snapshot read.
  func bindCaptureRoute(deviceID: AudioDeviceID, isBuiltIn: Bool, isBluetooth: Bool) {
    self.deviceID = deviceID
    captureDeviceIsBuiltIn = isBuiltIn
    captureDeviceIsBluetooth = isBluetooth
  }

  // Silent-mic watchdog. Re-arms after each fire so one session can recover from more
  // than one silent episode; two guards keep it from spinning the recovery loop:
  //   - `silentMicRecoveryCooldown`: suppress re-detection right after a fire so a freshly
  //     rebuilt/switched capture has time to deliver real audio before we judge it again.
  //   - `maxSilentMicFiresPerEpisode`: hard cap until genuine live PCM returns.
  // `silentMicDetectedFired` now means "recently fired, awaiting re-arm" (not a permanent latch).
  private var consecutiveSilentWindows: Int = 0
  private var silentMicDetectedFired: Bool = false
  private var silentMicFireCount: Int = 0
  private var lastSilentMicFireTime: CFAbsoluteTime = 0
  private var awaitingLiveMicSignal = false
  private let silentMicWindowThreshold: Int = 2  // windows of ~1s each
  private let silentMicRecoveryCooldown: CFAbsoluteTime = 3.0  // seconds to let recovery take effect
  private let maxSilentMicFiresPerEpisode: Int = 3

  /// Target sample rate for DeepGram
  private let targetSampleRate: Double = 16000

  // Resampling
  private var audioConverter: AVAudioConverter?
  private var inputFormat: AVAudioFormat?
  private var targetFormat: AVAudioFormat?
  private var detectedSampleRate: Double = 0.0
  // Flipped exactly once per convert() call by the synchronous AVAudioConverter input
  // block (a @Sendable closure) on the non-reentrant CoreAudio IO thread. nonisolated(unsafe)
  // because the IOProc is serial; it is reset at the top of every handleAudioInput() call.
  private nonisolated(unsafe) var hasConsumedInput = false

  // Audio level smoothing (for natural decay like system audio)
  private var smoothedLevel: Float = 0.0
  private let noiseFloor: Float = 0.005  // Very low threshold for preamp noise
  private let decayRate: Float = 0.85  // Decay multiplier per frame (lower = faster decay)

  // Device change handling
  private var isReconfiguring = false
  private let listenerQueue = DispatchQueue(label: "com.omi.audiocapture.listener")

  // Silent-mic watchdog state — tracks peak amplitude within a ~1 second window
  // so we can detect a Bluetooth mic that's alive-but-silent (A2DP profile conflict).
  private var watchdogWindowPeak: Int16 = 0
  private var watchdogWindowStart: CFAbsoluteTime = 0
  private var watchdogFrameCount = 0
  private var watchdogFirstFrameAt: CFAbsoluteTime?
  private var watchdogStartedAt: CFAbsoluteTime?
  private let silentMicWatchdogLock = NSLock()

  /// Dedicated queue for CoreAudio device operations (start/stop/reconfigure)
  /// to avoid blocking the main thread on AudioDeviceStart/Stop calls.
  private let audioQueue = DispatchQueue(label: "com.omi.audiocapture.device")

  // MARK: - Public Methods

  func resetSilentMicWatchdog() {
    silentMicWatchdogLock.lock()
    defer { silentMicWatchdogLock.unlock() }
    consecutiveSilentWindows = 0
    silentMicDetectedFired = false
    silentMicFireCount = 0
    lastSilentMicFireTime = 0
    awaitingLiveMicSignal = false
    watchdogWindowPeak = 0
    watchdogWindowStart = 0
    watchdogFrameCount = 0
    watchdogFirstFrameAt = nil
    watchdogStartedAt = CFAbsoluteTimeGetCurrent()
  }

  /// Classify one closed ~1-second watchdog window and update re-arm bookkeeping.
  ///
  /// Returns a `SilentMicDetection` when the mic has been silent for
  /// `silentMicWindowThreshold` consecutive windows and the watchdog is armed — the
  /// caller then invokes `onSilentMicDetected`. Returns `nil` otherwise. After a fire the
  /// watchdog suppresses re-detection until `silentMicRecoveryCooldown` has elapsed, then
  /// re-arms, so a mic that recovered and later re-wedged (or a recovery that did not take)
  /// is detected again — bounded by `maxSilentMicFiresPerEpisode` so an unrecoverable mic
  /// cannot loop the recovery path forever.
  ///
  /// `internal` (not `private`) so the recover-more-than-once-per-session contract can be
  /// unit-tested without driving real CoreAudio buffers.
  func evaluateSilentMicWindow(peak: Int16, isBluetooth: Bool, now: CFAbsoluteTime) -> SilentMicDetection? {
    silentMicWatchdogLock.lock()
    let recovered = takeLiveMicRecoveryLocked(peak: peak)
    let detection = evaluateSilentMicWindowLocked(peak: peak, isBluetooth: isBluetooth, now: now)
    silentMicWatchdogLock.unlock()
    if recovered { onLiveMicRecovered?() }
    return detection
  }

  private func takeLiveMicRecoveryLocked(peak: Int16) -> Bool {
    guard awaitingLiveMicSignal, peak > 5 else { return false }
    awaitingLiveMicSignal = false
    // Allow a later quiet episode to be observed after genuine recovery.
    // AppState retains the cross-driver rebuild budget, so this never opens
    // another rebuild loop after it elected to continue system audio.
    silentMicFireCount = 0
    silentMicDetectedFired = false
    return true
  }

  private func evaluateSilentMicWindowLocked(
    peak: Int16,
    isBluetooth: Bool,
    now: CFAbsoluteTime
  ) -> SilentMicDetection? {
    // peak ≤ 5 (≈ -76 dBFS) is effectively silent compared to real speech.
    if peak <= 5 {
      consecutiveSilentWindows += 1
    } else {
      consecutiveSilentWindows = 0
    }

    // Re-arm once the post-fire cooldown has elapsed.
    if silentMicDetectedFired, now - lastSilentMicFireTime >= silentMicRecoveryCooldown {
      silentMicDetectedFired = false
    }

    guard !silentMicDetectedFired,
      silentMicFireCount < maxSilentMicFiresPerEpisode,
      consecutiveSilentWindows >= silentMicWindowThreshold,
      isBluetooth || detectSilentMicOnAnyTransport
    else {
      return nil
    }

    let firedWindows = consecutiveSilentWindows
    silentMicDetectedFired = true
    awaitingLiveMicSignal = true
    silentMicFireCount += 1
    lastSilentMicFireTime = now
    // Require a fresh run of silent windows before the next fire so we never re-trigger
    // on the very next window.
    consecutiveSilentWindows = 0

    return SilentMicDetection(
      deviceID: deviceID,
      deviceDescription: currentDeviceDescription,
      consecutiveSilentWindows: firedWindows,
      isBluetoothTransport: isBluetooth,
      framesReceived: watchdogFrameCount,
      peak: peak,
      secondsToFirstFrame: watchdogFirstFrameAt.flatMap { first in
        watchdogStartedAt.map { max(0, first - $0) }
      }
    )
  }

  /// Check if microphone permission is granted
  static func checkPermission() -> Bool {
    if TestSpeechFile.isOn { return true }
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized:
      return true
    case .notDetermined, .denied, .restricted:
      return false
    @unknown default:
      return false
    }
  }

  /// Check if microphone permission was explicitly denied by the user
  static func isPermissionDenied() -> Bool {
    if TestSpeechFile.isOn { return false }
    return AVCaptureDevice.authorizationStatus(for: .audio) == .denied
  }

  /// Get the current authorization status
  static func authorizationStatus() -> AVAuthorizationStatus {
    if TestSpeechFile.isOn { return .authorized }
    return AVCaptureDevice.authorizationStatus(for: .audio)
  }

  /// Request microphone permission
  static func requestPermission() async -> Bool {
    if TestSpeechFile.isOn { return true }
    return await withCheckedContinuation { continuation in
      AVCaptureDevice.requestAccess(for: .audio) { granted in
        continuation.resume(returning: granted)
      }
    }
  }

  /// Start capturing audio from microphone
  /// - Parameters:
  ///   - onAudioChunk: Callback receiving 16-bit PCM audio data chunks at 16kHz
  ///   - onAudioLevel: Optional callback receiving normalized audio level (0.0 - 1.0)
  func startCapture(onAudioChunk: @escaping AudioChunkHandler, onAudioLevel: AudioLevelHandler? = nil) async throws {
    guard !isCapturing else {
      log("AudioCapture: Already capturing")
      return
    }

    resetSilentMicWatchdog()

    // All CoreAudio HAL calls (AudioObjectGetPropertyData, AudioDeviceStart, etc.) are
    // synchronous IPC to coreaudiod via mach_msg. After wake from sleep the daemon can
    // take seconds to respond, blocking the caller. Dispatch the entire setup to audioQueue,
    // mirroring the pattern already used in stopCapture() and handleConfigurationChange().
    // The callback assignments live on audioQueue too: the serial queue is the single
    // owner of all state the HAL IO thread reads (callbacks, converter, formats), so a
    // stop's deferred clear and a restart's fresh assignment can never interleave.
    try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
      audioQueue.async { [weak self] in
        guard let self else {
          continuation.resume()
          return
        }
        self.onAudioChunk = onAudioChunk
        self.onAudioLevel = onAudioLevel
        do {
          try self.startCaptureOnQueue()
          continuation.resume()
        } catch {
          continuation.resume(throwing: error)
        }
      }
    }
  }

  /// Performs all blocking CoreAudio HAL setup. Must be called on audioQueue, not the main thread.
  private func startCaptureOnQueue() throws {
    resetSilentMicWatchdog()
    if TestSpeechFile.isOn { return try startSpeechFileOnQueue() }

    // 1. Resolve input device: explicit override wins while available, otherwise
    // fall back to the system default instead of pinning capture to a stale device.
    let inputDeviceID = try resolveInputDeviceID()
    bindCaptureRoute(
      deviceID: inputDeviceID,
      isBuiltIn: inputDeviceID == Self.findBuiltInMicDeviceID(),
      isBluetooth: Self.isBluetoothTransport(deviceID: inputDeviceID))
    registerActiveCapture(deviceID: inputDeviceID)

    // 2. Get device stream format
    guard let streamFormat = getStreamFormat(for: deviceID) else {
      unregisterActiveCapture()
      throw AudioCaptureError.noInputAvailable
    }

    detectedSampleRate = streamFormat.mSampleRate
    log("AudioCapture: Hardware format - \(streamFormat.mSampleRate)Hz, \(streamFormat.mChannelsPerFrame) channels")

    // 3. Create mono input format (we mix to mono before conversion)
    guard
      let inputFmt = AVAudioFormat(
        commonFormat: .pcmFormatFloat32,
        sampleRate: streamFormat.mSampleRate,
        channels: 1,
        interleaved: false
      )
    else {
      unregisterActiveCapture()
      throw AudioCaptureError.converterCreationFailed
    }
    self.inputFormat = inputFmt

    // 4. Create target format: Float32 at 16kHz mono
    guard let targetFmt = AVAudioFormat(standardFormatWithSampleRate: targetSampleRate, channels: 1) else {
      unregisterActiveCapture()
      throw AudioCaptureError.converterCreationFailed
    }
    self.targetFormat = targetFmt

    log("AudioCapture: Target format - \(targetFmt.sampleRate)Hz, \(targetFmt.channelCount) channels, Float32")

    // 5. Create audio converter for resampling
    guard let converter = AVAudioConverter(from: inputFmt, to: targetFmt) else {
      unregisterActiveCapture()
      throw AudioCaptureError.converterCreationFailed
    }
    self.audioConverter = converter

    // 6. Create IOProc on the input device directly (no aggregate device)
    var procID: AudioDeviceIOProcID?
    let ioProcStatus = AudioDeviceCreateIOProcIDWithBlock(&procID, deviceID, nil) {
      [weak self] inNow, inInputData, inInputTime, outOutputData, inOutputTime in
      self?.handleAudioInput(inInputData, timestamp: inInputTime)
    }

    guard ioProcStatus == noErr, let validProcID = procID else {
      unregisterActiveCapture()
      throw AudioCaptureError.engineStartFailed(
        NSError(
          domain: "AudioCapture", code: Int(ioProcStatus),
          userInfo: [NSLocalizedDescriptionKey: "Failed to create IOProc: \(ioProcStatus)"])
      )
    }
    self.ioProcID = validProcID

    // 7. Start the device
    let startStatus = AudioDeviceStart(deviceID, validProcID)
    guard startStatus == noErr else {
      AudioDeviceDestroyIOProcID(deviceID, validProcID)
      self.ioProcID = nil
      unregisterActiveCapture()
      throw AudioCaptureError.engineStartFailed(
        NSError(
          domain: "AudioCapture", code: Int(startStatus),
          userInfo: [NSLocalizedDescriptionKey: "Failed to start device: \(startStatus)"])
      )
    }

    isCapturing = true
    log("AudioCapture: Started capturing")

    // 8. Install property listeners for device changes
    installPropertyListeners()
  }

  // Both only on audioQueue.
  private var speechFileTimer: DispatchSourceTimer?
  private var speechFileFramesSent = 0

  /// Hands over the file's sound as a device would: 48 kHz, one channel, 512 frames at a time, in real time.
  private func startSpeechFileOnQueue() throws {
    let rate = TestSpeechFile.sampleRate
    let frames = 512
    guard
      let inputFmt = AVAudioFormat(
        commonFormat: .pcmFormatFloat32, sampleRate: rate, channels: 1, interleaved: false),
      let targetFmt = AVAudioFormat(standardFormatWithSampleRate: targetSampleRate, channels: 1),
      let converter = AVAudioConverter(from: inputFmt, to: targetFmt)
    else { throw AudioCaptureError.converterCreationFailed }
    bindCaptureRoute(deviceID: kAudioObjectUnknown, isBuiltIn: true, isBluetooth: false)
    registerActiveCapture(deviceID: kAudioObjectUnknown)
    detectedSampleRate = rate
    inputFormat = inputFmt
    targetFormat = targetFmt
    audioConverter = converter
    isCapturing = true

    speechFileTimer?.cancel()
    speechFileFramesSent = 0
    let began = DispatchTime.now()
    let beganAt = Date().timeIntervalSince1970
    let timer = DispatchSource.makeTimerSource(queue: audioQueue)
    timer.schedule(deadline: .now() + .milliseconds(10), repeating: .milliseconds(10), leeway: .milliseconds(1))
    timer.setEventHandler { [weak self] in
      guard let self, self.isCapturing else { return }
      let passed = Double(DispatchTime.now().uptimeNanoseconds - began.uptimeNanoseconds) / 1_000_000_000
      while Double(self.speechFileFramesSent + frames) <= passed * rate, self.isCapturing {
        let at = beganAt + Double(self.speechFileFramesSent) / rate
        var samples = TestSpeechFile.shared.samples(at: at, count: frames)
        self.speechFileFramesSent += frames
        samples.withUnsafeMutableBytes { raw in
          var list = AudioBufferList(
            mNumberBuffers: 1,
            mBuffers: AudioBuffer(mNumberChannels: 1, mDataByteSize: UInt32(raw.count), mData: raw.baseAddress))
          self.handleAudioInput(&list, timestamp: nil)
        }
      }
    }
    speechFileTimer = timer
    timer.resume()
    log("AudioCapture: Started capturing (test speech file, no device)")
  }

  /// Stop capturing audio
  func stopCapture() {
    resetSilentMicWatchdog()
    guard isCapturing else { return }

    removePropertyListeners()

    // Capture values before clearing state so we can dispatch the heavy
    // CoreAudio calls off the main thread.
    let procID = self.ioProcID
    let devID = self.deviceID

    ioProcID = nil
    deviceID = kAudioObjectUnknown
    isCapturing = false
    isReconfiguring = false
    isTrackingOverrideDevice = false

    // Do NOT release the state handleAudioInput reads (callbacks, converter,
    // formats, detectedSampleRate) here: the CoreAudio HAL IO thread can still be
    // inside handleAudioInput until AudioDeviceStop below returns, and nil-ing
    // ARC references from the main thread races its reads (torn retain/release →
    // intermittent crash on stop; detectedSampleRate=0 would divide-by-zero the
    // resample math). The serial audioQueue quiesces the IOProc first and then
    // clears; startCapture assigns this state on the same queue, so a stop's
    // clear and a restart's fresh assignment can never interleave.
    // AudioDeviceStop can block waiting for the IO thread — run off main thread.
    let teardownToken = activeCaptureToken
    audioQueue.async { [weak self] in
      if let procID = procID, devID != kAudioObjectUnknown {
        AudioDeviceStop(devID, procID)
        AudioDeviceDestroyIOProcID(devID, procID)
      }
      // Token unregister: releases physical ownership only after the HAL
      // teardown above completes, still runs if the service was deallocated
      // while this block waited, and can never collide with a replacement
      // service's registration (no reliance on weak self or address identity).
      AudioCaptureService.unregisterActiveCapture(token: teardownToken)
      guard let self else { return }
      self.speechFileTimer?.cancel()
      self.speechFileTimer = nil
      self.onAudioChunk = nil
      self.onAudioLevel = nil
      self.audioConverter = nil
      self.inputFormat = nil
      self.targetFormat = nil
      self.detectedSampleRate = 0.0
      self.smoothedLevel = 0.0
    }

    log("AudioCapture: Stopped capturing")
  }

  /// Wait until every CoreAudio stop/destroy operation already enqueued by
  /// `stopCapture()` has completed. Effective-owner replacement uses this as
  /// a hard physical boundary before the new owner becomes visible.
  func waitForPhysicalStop() async {
    await withCheckedContinuation { continuation in
      audioQueue.async {
        continuation.resume()
      }
    }
  }

  /// Check if currently capturing
  var capturing: Bool {
    return isCapturing
  }

  /// The input devices currently available to use for microphone capture.
  static func availableInputDevices() -> [InputDevice] {
    audioDeviceIDs().compactMap { deviceID in
      guard
        isAvailableInputDevice(deviceID),
        let uid = deviceStringProperty(deviceID, selector: kAudioDevicePropertyDeviceUID)
      else { return nil }

      return InputDevice(
        id: deviceID,
        uid: uid,
        name: deviceStringProperty(deviceID, selector: kAudioObjectPropertyName) ?? "Microphone"
      )
    }
    .sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
  }

  /// Resolve a persisted CoreAudio device UID to its current numeric ID.
  static func inputDeviceID(forUID uid: String) -> AudioDeviceID? {
    availableInputDevices().first(where: { $0.uid == uid })?.id
  }

  /// Ray-Ban Meta / Oakley Meta glasses expose no vendor API on macOS; the
  /// input-device name is the only identity signal, so match Meta's product
  /// names precisely rather than anything containing "glass".
  static func isMetaGlassesName(_ name: String) -> Bool {
    let lower = name.lowercased()
    // Real glasses often present their EssilorLuxottica codename rather than a
    // product name — observed as "EL AI 000F" on hardware. Prefix-anchored so
    // it cannot swallow unrelated names like "El Camino AI".
    return lower.contains("ray-ban") || lower.contains("rayban")
      || lower.contains("oakley meta") || lower.contains("meta glasses")
      || lower.hasPrefix("el ai ")
  }

  /// Human-readable name for a CoreAudio device.
  static func deviceName(for deviceID: AudioDeviceID) -> String? {
    deviceStringProperty(deviceID, selector: kAudioObjectPropertyName)
  }

  /// UserDefaults key for the user's explicit microphone choice ("" = system default).
  static let preferredInputUIDDefaultsKey = DefaultsKey.preferredMicrophoneDeviceUID.rawValue

  /// Serializes every preferred-microphone HAL resolution onto one queue: the
  /// enumeration has no deadline against a wedged driver, so concurrent callers
  /// (session metadata, capture open, retries) must strand at most one worker —
  /// later requests wait behind it instead of spawning more blocked tasks.
  private static let preferredMicResolveQueue = DispatchQueue(
    label: "com.omi.preferred-mic-resolve", qos: .userInitiated)

  /// Resolve the persisted preferred-microphone UID to its current device ID
  /// and display name, off the calling actor. Returns nil when no selection is
  /// set or the device is unavailable.
  static func resolvePreferredMicrophone() async -> (id: AudioDeviceID, name: String?)? {
    let uid = UserDefaults.standard.string(forKey: preferredInputUIDDefaultsKey) ?? ""
    guard !uid.isEmpty else { return nil }
    return await withCheckedContinuation { continuation in
      preferredMicResolveQueue.async {
        guard let id = inputDeviceID(forUID: uid) else {
          continuation.resume(returning: nil)
          return
        }
        continuation.resume(returning: (id: id, name: deviceName(for: id)))
      }
    }
  }

  // MARK: - Active-capture registry
  //
  // Tracks which devices are held by a live capture so other audio consumers
  // (push-to-talk) can avoid opening a second IOProc against the same device
  // — or joining a Bluetooth mic's A2DP↔HFP profile flap — which races the
  // two instances' stream-format reconfiguration paths.
  private static let activeCapturesLock = NSLock()
  // nonisolated(unsafe): every access is guarded by activeCapturesLock (same
  // pattern as ScreenCaptureService's lock-guarded statics).
  nonisolated(unsafe) private static var activeCaptures: [UUID: AudioDeviceID] = [:]

  /// Per-instance registration token. Deliberately NOT ObjectIdentifier: the
  /// queued HAL-teardown unregister can run after this service deallocates,
  /// and a replacement service allocated at the same address would collide on
  /// an identity key — the stale removal would then delete the replacement's
  /// live entry. A UUID can never be reused by a new instance.
  private let activeCaptureToken = UUID()

  private func registerActiveCapture(deviceID: AudioDeviceID) {
    Self.activeCapturesLock.lock()
    Self.activeCaptures[activeCaptureToken] = deviceID
    Self.activeCapturesLock.unlock()
  }

  private func unregisterActiveCapture() {
    Self.unregisterActiveCapture(token: activeCaptureToken)
  }

  /// Token form so a queued HAL-teardown block can release the registry entry
  /// after AudioDeviceStop completes even when the service itself was
  /// deallocated while the block waited.
  private static func unregisterActiveCapture(token: UUID) {
    activeCapturesLock.lock()
    activeCaptures.removeValue(forKey: token)
    activeCapturesLock.unlock()
  }

  /// True when a live capture already holds this device.
  static func isDeviceActivelyCaptured(
    _ deviceID: AudioDeviceID,
    excluding excludedCapture: AudioCaptureService? = nil
  ) -> Bool {
    activeCapturesLock.lock()
    defer { activeCapturesLock.unlock() }
    let excludedToken = excludedCapture?.activeCaptureToken
    return activeCaptures.contains { token, activeDeviceID in
      activeDeviceID == deviceID && token != excludedToken
    }
  }

  /// True when any capture is currently running in this process.
  static func hasActiveCapture(excluding excludedCapture: AudioCaptureService? = nil) -> Bool {
    activeCapturesLock.lock()
    defer { activeCapturesLock.unlock() }
    guard let excludedCapture else { return !activeCaptures.isEmpty }
    return activeCaptures.keys.contains { $0 != excludedCapture.activeCaptureToken }
  }

  /// Get the name of the current default input device (microphone)
  static func getCurrentMicrophoneName() -> String? {
    guard let deviceID = currentDefaultInputDeviceID() else { return nil }
    return deviceStringProperty(deviceID, selector: kAudioObjectPropertyName)
  }

  // MARK: - Private Methods

  private func resolveInputDeviceID() throws -> AudioDeviceID {
    if let override = overrideDeviceID {
      if Self.isAvailableInputDevice(override) {
        log("AudioCapture: Using override device ID \(override)")
        isTrackingOverrideDevice = true
        return override
      }
      log("AudioCapture: Override device ID \(override) is unavailable; falling back to default input")
    }

    guard let defaultDeviceID = Self.currentDefaultInputDeviceID() else {
      throw AudioCaptureError.noInputAvailable
    }
    isTrackingOverrideDevice = false
    return defaultDeviceID
  }

  static func currentDefaultInputDeviceID() -> AudioDeviceID? {
    var deviceID: AudioDeviceID = kAudioObjectUnknown
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioHardwarePropertyDefaultInputDevice,
      mScope: kAudioObjectPropertyScopeGlobal,
      mElement: kAudioObjectPropertyElementMain
    )

    let status = AudioObjectGetPropertyData(
      AudioObjectID(kAudioObjectSystemObject),
      &address,
      0,
      nil,
      &size,
      &deviceID
    )

    guard status == noErr, isAvailableInputDevice(deviceID) else { return nil }
    return deviceID
  }

  private static func isAvailableInputDevice(_ deviceID: AudioDeviceID) -> Bool {
    deviceID != kAudioObjectUnknown && deviceID != kAudioDeviceUnknown && deviceHasInputChannels(deviceID)
  }

  private static func audioDeviceIDs() -> [AudioDeviceID] {
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioHardwarePropertyDevices,
      mScope: kAudioObjectPropertyScopeGlobal,
      mElement: kAudioObjectPropertyElementMain
    )
    var size: UInt32 = 0
    guard
      AudioObjectGetPropertyDataSize(
        AudioObjectID(kAudioObjectSystemObject),
        &address,
        0,
        nil,
        &size
      ) == noErr
    else { return [] }

    let count = Int(size) / MemoryLayout<AudioDeviceID>.size
    guard count > 0 else { return [] }
    var deviceIDs = [AudioDeviceID](repeating: kAudioObjectUnknown, count: count)
    guard
      AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject),
        &address,
        0,
        nil,
        &size,
        &deviceIDs
      ) == noErr
    else { return [] }
    return deviceIDs
  }

  private static func deviceStringProperty(_ deviceID: AudioDeviceID, selector: AudioObjectPropertySelector) -> String?
  {
    var value: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    var address = AudioObjectPropertyAddress(
      mSelector: selector,
      mScope: kAudioObjectPropertyScopeGlobal,
      mElement: kAudioObjectPropertyElementMain
    )
    guard
      AudioObjectGetPropertyData(deviceID, &address, 0, nil, &size, &value) == noErr,
      let string = value?.takeRetainedValue()
    else { return nil }
    return string as String
  }

  /// Get stream format for a device on input scope
  private func getStreamFormat(for deviceID: AudioObjectID) -> AudioStreamBasicDescription? {
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioDevicePropertyStreamFormat,
      mScope: kAudioDevicePropertyScopeInput,
      mElement: kAudioObjectPropertyElementMain
    )

    var format = AudioStreamBasicDescription()
    var size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)

    let status = AudioObjectGetPropertyData(
      deviceID,
      &address,
      0,
      nil,
      &size,
      &format
    )

    return status == noErr ? format : nil
  }

  /// Frames a `sourceSampleRate`→`targetSampleRate` conversion of `frameCount` input
  /// frames produces. Returns 0 when the source rate is unknown (0): dividing by a
  /// zero rate yields `.infinity`, and `AVAudioFrameCount(.infinity)` traps the
  /// real-time IOProc thread — reachable when a device reports no rate at start or
  /// `stopCapture` zeroes `detectedSampleRate` mid-callback. Pure math, unit-testable.
  static func resampledFrameCapacity(
    frameCount: AVAudioFrameCount, sourceSampleRate: Double, targetSampleRate: Double
  ) -> AVAudioFrameCount {
    guard frameCount > 0, sourceSampleRate > 0, targetSampleRate > 0 else { return 0 }
    return AVAudioFrameCount(ceil(Double(frameCount) * targetSampleRate / sourceSampleRate))
  }

  /// Linear16 chunks at or below the watchdog's five-count floor are silence.
  /// Cloud capture must not stream these chunks during a silent route probe.
  static func containsLivePCM(_ data: Data) -> Bool {
    data.withUnsafeBytes { buffer in
      let bytes = buffer.bindMemory(to: UInt8.self)
      guard bytes.count >= 2 else { return false }
      for offset in stride(from: 0, to: bytes.count - 1, by: 2) {
        let sample = Int16(bitPattern: UInt16(bytes[offset]) | (UInt16(bytes[offset + 1]) << 8))
        if sample < -5 || sample > 5 { return true }
      }
      return false
    }
  }

  /// Handle incoming audio data from the IOProc callback
  private func handleAudioInput(_ inputData: UnsafePointer<AudioBufferList>?, timestamp: UnsafePointer<AudioTimeStamp>?)
  {
    guard isCapturing,
      let bufferList = inputData?.pointee,
      let converter = audioConverter,
      let targetFmt = targetFormat,
      let inputFmt = inputFormat
    else { return }

    let buffer = bufferList.mBuffers
    guard let data = buffer.mData, buffer.mDataByteSize > 0 else { return }

    let bytesPerFrame = UInt32(MemoryLayout<Float32>.size) * buffer.mNumberChannels
    guard bytesPerFrame > 0 else { return }
    let frameCount = buffer.mDataByteSize / bytesPerFrame
    guard frameCount > 0 else { return }

    // Create mono input buffer for converter
    guard let inputBuffer = AVAudioPCMBuffer(pcmFormat: inputFmt, frameCapacity: frameCount) else { return }
    inputBuffer.frameLength = frameCount

    let srcPtr = data.assumingMemoryBound(to: Float32.self)
    let channelCount = Int(buffer.mNumberChannels)
    guard let floatData = inputBuffer.floatChannelData else { return }
    let monoPtr = floatData[0]

    if channelCount >= 2 {
      // Mix stereo to mono by averaging channels
      for i in 0..<Int(frameCount) {
        let left = srcPtr[i * channelCount]
        let right = srcPtr[i * channelCount + 1]
        monoPtr[i] = (left + right) / 2.0
      }
    } else {
      // Already mono, just copy
      memcpy(monoPtr, srcPtr, Int(buffer.mDataByteSize))
    }

    // Convert to target format (16kHz mono)
    let outputFrameCapacity = Self.resampledFrameCapacity(
      frameCount: frameCount, sourceSampleRate: detectedSampleRate, targetSampleRate: targetSampleRate)
    guard outputFrameCapacity > 0,
      let outputBuffer = AVAudioPCMBuffer(pcmFormat: targetFmt, frameCapacity: outputFrameCapacity)
    else { return }

    var error: NSError?
    hasConsumedInput = false

    let inputBlock: AVAudioConverterInputBlock = { inNumPackets, outStatus in
      if self.hasConsumedInput {
        outStatus.pointee = .noDataNow
        return nil
      }
      self.hasConsumedInput = true
      outStatus.pointee = .haveData
      return inputBuffer
    }

    converter.convert(to: outputBuffer, error: &error, withInputFrom: inputBlock)

    if let error = error {
      logError("AudioCapture: Conversion error", error: error)
      return
    }

    // Convert Float32 samples to Int16 (linear16 PCM for DeepGram)
    guard let channelData = outputBuffer.floatChannelData?[0] else { return }

    let processedFrameLength = Int(outputBuffer.frameLength)
    var pcmData = [Int16]()
    pcmData.reserveCapacity(processedFrameLength)
    var windowPeak: Int16 = 0

    for i in 0..<processedFrameLength {
      let sample = channelData[i]
      // Clamp and convert to Int16 range (-32768 to 32767)
      let pcmSample = Int16(max(-32768, min(32767, sample * 32767)))
      pcmData.append(pcmSample)

      // Accumulate the silent-mic peak while converting samples to avoid an
      // extra pass on the audio callback hot path.
      let absoluteSample = pcmSample == Int16.min ? Int16.max : Int16(pcmSample.magnitude)
      if absoluteSample > windowPeak { windowPeak = absoluteSample }
    }

    // Convert to Data (little-endian, which is native on Apple platforms)
    let byteData = pcmData.withUnsafeBufferPointer { buffer in
      return Data(buffer: buffer)
    }

    // Silent-mic watchdog: macOS can accept the IOProc but deliver only zero samples.
    // Bluetooth inputs recover by switching to the built-in mic; PTT can opt into
    // all-transport detection so a stale built-in/default route triggers a full rebuild.
    // Classify once every ~1s window. Windows keep rolling after a fire (unlike a
    // one-shot latch) so the watchdog observes recovery and can re-arm for a second
    // episode — see `evaluateSilentMicWindow`.
    let nowAbs = CFAbsoluteTimeGetCurrent()
    let isBluetooth = captureDeviceIsBluetooth
    silentMicWatchdogLock.lock()
    watchdogFrameCount += processedFrameLength
    if watchdogFirstFrameAt == nil { watchdogFirstFrameAt = nowAbs }
    if windowPeak > watchdogWindowPeak { watchdogWindowPeak = windowPeak }
    if watchdogWindowStart == 0 { watchdogWindowStart = nowAbs }
    let detection: SilentMicDetection?
    let recovered: Bool
    if nowAbs - watchdogWindowStart >= 1.0 {
      recovered = takeLiveMicRecoveryLocked(peak: watchdogWindowPeak)
      detection = evaluateSilentMicWindowLocked(peak: watchdogWindowPeak, isBluetooth: isBluetooth, now: nowAbs)
      watchdogWindowPeak = 0
      watchdogWindowStart = nowAbs
    } else {
      detection = nil
      recovered = false
    }
    silentMicWatchdogLock.unlock()
    if recovered { onLiveMicRecovered?() }
    if let detection {
      if isBluetooth {
        log(
          "AudioCapture: Bluetooth mic returning silence for \(detection.consecutiveSilentWindows)s — falling back to built-in mic"
        )
      } else {
        log(
          "AudioCapture: Input device returning silence for \(detection.consecutiveSilentWindows)s — rebuilding CoreAudio capture"
        )
      }
      let handler = onSilentMicDetected
      DispatchQueue.main.async { handler?(detection) }
    }

    // Calculate and report audio level (RMS normalized to 0.0 - 1.0)
    // Uses smoothing and decay to match system audio behavior
    if let levelHandler = onAudioLevel, !pcmData.isEmpty {
      let sumOfSquares: Float = pcmData.reduce(0.0) { acc, sample in
        let normalized = Float(sample) / 32767.0
        return acc + normalized * normalized
      }
      let rms = sqrt(sumOfSquares / Float(pcmData.count))

      // Apply soft noise floor - subtract noise but don't hard cutoff
      let cleanedRms = max(0.0, rms - noiseFloor)

      // Smoothing: if current level is higher, jump to it; if lower, decay gradually
      // This matches how system audio naturally behaves and feels more responsive
      if cleanedRms > smoothedLevel {
        // Rising: follow immediately for responsiveness
        smoothedLevel = cleanedRms
      } else {
        // Falling: decay gradually for smooth animation
        smoothedLevel = smoothedLevel * decayRate
        // If decayed level is very small, snap to zero to avoid endless tiny values
        if smoothedLevel < 0.001 {
          smoothedLevel = 0.0
        }
      }

      let level = min(Float(1.0), smoothedLevel)
      DispatchQueue.main.async {
        levelHandler(level)
      }
    }

    // Send to callback
    onAudioChunk?(byteData)
  }

  // MARK: - Property Listeners

  private func installPropertyListeners() {
    registerActiveCapture(deviceID: deviceID)
    updateDefaultDeviceListener()
    installDeviceFormatListener()
  }

  private func updateDefaultDeviceListener() {
    if isTrackingOverrideDevice {
      removeDefaultDeviceListener()
      return
    }

    guard defaultDeviceListenerBlock == nil else { return }

    // Listen for default input device changes when the resolved capture device
    // is the system default. If an explicit override was requested but is
    // unavailable, capture falls back to the default and must still observe
    // default-device changes.
    var defaultDeviceAddress = AudioObjectPropertyAddress(
      mSelector: kAudioHardwarePropertyDefaultInputDevice,
      mScope: kAudioObjectPropertyScopeGlobal,
      mElement: kAudioObjectPropertyElementMain
    )

    let deviceBlock: AudioObjectPropertyListenerBlock = { [weak self] numberAddresses, addresses in
      guard let self else { return }
      self.audioQueue.async {
        self.handleConfigurationChange()
      }
    }
    self.defaultDeviceListenerBlock = deviceBlock

    AudioObjectAddPropertyListenerBlock(
      AudioObjectID(kAudioObjectSystemObject),
      &defaultDeviceAddress,
      listenerQueue,
      deviceBlock
    )
  }

  private func installDeviceFormatListener() {
    guard deviceFormatListenerBlock == nil else { return }

    // Listen for format changes on current device
    var formatAddress = AudioObjectPropertyAddress(
      mSelector: kAudioDevicePropertyStreamFormat,
      mScope: kAudioDevicePropertyScopeInput,
      mElement: kAudioObjectPropertyElementMain
    )

    let formatBlock: AudioObjectPropertyListenerBlock = { [weak self] numberAddresses, addresses in
      guard let self else { return }
      self.audioQueue.async {
        self.handleConfigurationChange()
      }
    }
    self.deviceFormatListenerBlock = formatBlock

    AudioObjectAddPropertyListenerBlock(
      deviceID,
      &formatAddress,
      listenerQueue,
      formatBlock
    )
  }

  private func removePropertyListeners() {
    removeDefaultDeviceListener()
    removeDeviceFormatListener()
  }

  private func removeDefaultDeviceListener() {
    if let block = defaultDeviceListenerBlock {
      var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDefaultInputDevice,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
      )
      AudioObjectRemovePropertyListenerBlock(
        AudioObjectID(kAudioObjectSystemObject),
        &address,
        listenerQueue,
        block
      )
      defaultDeviceListenerBlock = nil
    }
  }

  private func removeDeviceFormatListener() {
    if let block = deviceFormatListenerBlock, deviceID != kAudioObjectUnknown {
      var address = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyStreamFormat,
        mScope: kAudioDevicePropertyScopeInput,
        mElement: kAudioObjectPropertyElementMain
      )
      AudioObjectRemovePropertyListenerBlock(
        deviceID,
        &address,
        listenerQueue,
        block
      )
      deviceFormatListenerBlock = nil
    }
  }

  // MARK: - Device Change Handling

  /// Handle audio configuration change (e.g., user switched microphone)
  /// Runs on audioQueue to avoid blocking the main thread.
  private func handleConfigurationChange() {
    guard isCapturing, !isReconfiguring else { return }
    isReconfiguring = true
    // One clock per reconfiguration episode, not per attempt: the budget is how long the
    // device may take to come back, so it must span the whole retry chain.
    reconfigurationStartedAt = DispatchTime.now()

    log("AudioCapture: Configuration changed, restarting with new device...")
    let routeHandler = onInputRouteChanged
    DispatchQueue.main.async { routeHandler?() }

    // Stop IOProc on old device
    if let procID = ioProcID, deviceID != kAudioObjectUnknown {
      AudioDeviceStop(deviceID, procID)
      AudioDeviceDestroyIOProcID(deviceID, procID)
      ioProcID = nil
    }

    // Remove old format listener (device may have changed).
    removeDeviceFormatListener()

    // Delay to let the audio hardware settle after device change
    audioQueue.asyncAfter(deadline: .now() + 0.3) { [weak self] in
      self?.reconfigureAfterChange(retryCount: 0)
    }
  }

  /// How long reconfiguration keeps trying before it concedes the device is gone, and the
  /// ceiling on the gap between attempts.
  ///
  /// The shipped policy was three retries at 1s, 2s and 3s — six seconds, then a permanent
  /// stop. That is far shorter than the devices that actually need it take to settle:
  /// aggregate and virtual inputs renegotiate their stream format while another audio app
  /// holds them, and every renegotiation fires the format listener, so the window has to
  /// outlast the other application rather than the hardware. Six seconds does not.
  private static let reconfigurationRetryWindow: TimeInterval = 300
  private static let maxReconfigurationRetryDelay: TimeInterval = 30

  /// The wait before the next attempt, or nil once the window is spent.
  ///
  /// Bounded by elapsed time rather than attempt count so the policy states the thing that
  /// matters — how long a user's chosen microphone may take to come back — instead of a
  /// number of tries whose meaning changes with the backoff curve. A device that really is
  /// gone still ends in a give-up; it just is not one that fires while the device is merely
  /// busy.
  nonisolated static func reconfigurationRetryDelay(
    retryCount: Int,
    elapsed: TimeInterval
  ) -> TimeInterval? {
    let remaining = reconfigurationRetryWindow - elapsed
    guard remaining > 0 else { return nil }
    let backoff = min(pow(2.0, Double(max(retryCount, 0))), maxReconfigurationRetryDelay)
    // Clamp to what is left: an unclamped backoff late in the episode schedules an attempt
    // past the deadline the window is supposed to be, so the budget would mean one thing in
    // the doc comment and another in the schedule.
    return min(backoff, remaining)
  }

  /// Seconds between a monotonic mark and now. `DispatchTime` is unsigned and cannot run
  /// backwards, so the only way `now` precedes `start` is a caller passing a future mark;
  /// that reads as zero elapsed rather than underflowing into a vast interval.
  nonisolated static func monotonicElapsed(since start: DispatchTime) -> TimeInterval {
    let now = DispatchTime.now().uptimeNanoseconds
    guard now > start.uptimeNanoseconds else { return 0 }
    return TimeInterval(now - start.uptimeNanoseconds) / 1_000_000_000
  }

  private func reconfigureAfterChange(retryCount: Int) {
    guard
      Self.shouldRunDeferredReconfiguration(
        isCapturing: isCapturing,
        isReconfiguring: isReconfiguring
      )
    else { return }
    let newDeviceID: AudioDeviceID
    do {
      newDeviceID = try resolveInputDeviceID()
    } catch {
      log("AudioCapture: No valid input device after config change (attempt \(retryCount + 1))")
      retryOrGiveUp(retryCount: retryCount)
      return
    }

    bindCaptureRoute(
      deviceID: newDeviceID,
      isBuiltIn: newDeviceID == Self.findBuiltInMicDeviceID(),
      isBluetooth: Self.isBluetoothTransport(deviceID: newDeviceID))
    registerActiveCapture(deviceID: newDeviceID)

    // Get new format
    guard let streamFormat = getStreamFormat(for: deviceID) else {
      log("AudioCapture: Failed to get stream format (attempt \(retryCount + 1))")
      retryOrGiveUp(retryCount: retryCount)
      return
    }

    guard streamFormat.mSampleRate > 0, streamFormat.mChannelsPerFrame > 0 else {
      log("AudioCapture: No valid format after config change (attempt \(retryCount + 1))")
      retryOrGiveUp(retryCount: retryCount)
      return
    }

    detectedSampleRate = streamFormat.mSampleRate
    log(
      "AudioCapture: New hardware format - \(streamFormat.mSampleRate)Hz, \(streamFormat.mChannelsPerFrame) channels (attempt \(retryCount + 1))"
    )

    // Recreate input format and converter
    guard
      let inputFmt = AVAudioFormat(
        commonFormat: .pcmFormatFloat32,
        sampleRate: streamFormat.mSampleRate,
        channels: 1,
        interleaved: false
      )
    else {
      logError("AudioCapture: Failed to create input format")
      retryOrGiveUp(retryCount: retryCount)
      return
    }
    self.inputFormat = inputFmt

    guard let targetFmt = targetFormat,
      let newConverter = AVAudioConverter(from: inputFmt, to: targetFmt)
    else {
      logError("AudioCapture: Failed to create converter for new format")
      retryOrGiveUp(retryCount: retryCount)
      return
    }
    audioConverter = newConverter

    // Create new IOProc
    var procID: AudioDeviceIOProcID?
    let ioProcStatus = AudioDeviceCreateIOProcIDWithBlock(&procID, deviceID, nil) {
      [weak self] inNow, inInputData, inInputTime, outOutputData, inOutputTime in
      self?.handleAudioInput(inInputData, timestamp: inInputTime)
    }

    guard ioProcStatus == noErr, let validProcID = procID else {
      logError("AudioCapture: Failed to create IOProc: \(ioProcStatus) (attempt \(retryCount + 1))")
      retryOrGiveUp(retryCount: retryCount)
      return
    }
    self.ioProcID = validProcID

    // Start device
    let startStatus = AudioDeviceStart(deviceID, validProcID)
    guard startStatus == noErr else {
      logError("AudioCapture: Failed to start device: \(startStatus) (attempt \(retryCount + 1))")
      AudioDeviceDestroyIOProcID(deviceID, validProcID)
      self.ioProcID = nil
      retryOrGiveUp(retryCount: retryCount)
      return
    }

    updateDefaultDeviceListener()
    installDeviceFormatListener()

    log("AudioCapture: Restarted with new configuration")
    isReconfiguring = false
    reconfigurationStartedAt = nil
  }

  nonisolated static func shouldRunDeferredReconfiguration(
    isCapturing: Bool,
    isReconfiguring: Bool
  ) -> Bool {
    isCapturing && isReconfiguring
  }

  private func retryOrGiveUp(retryCount: Int) {
    let elapsed = reconfigurationStartedAt.map { Self.monotonicElapsed(since: $0) } ?? 0
    if let delay = Self.reconfigurationRetryDelay(retryCount: retryCount, elapsed: elapsed) {
      log("AudioCapture: Retrying in \(delay)s (\(Int(elapsed))s elapsed)...")
      audioQueue.asyncAfter(deadline: .now() + delay) { [weak self] in
        self?.reconfigureAfterChange(retryCount: retryCount + 1)
      }
    } else {
      logError("AudioCapture: Giving up after \(Int(elapsed))s of reconfiguration attempts")
      concedeUnrecoverableCapture()
    }
  }

  /// The give-up half of reconfiguration: stop owning the device and tell the owner once.
  /// Guarded on `isCapturing` so a concede that races `stopCapture()`, or a second concede,
  /// cannot report a death the owner did not have.
  func concedeUnrecoverableCapture() {
    guard isCapturing else { return }
    // Clearing isCapturing makes stopCapture() and deinit skip their
    // listener cleanup, so the still-registered CoreAudio listeners must be
    // removed here or repeated unrecoverable route changes leak them.
    removePropertyListeners()
    isReconfiguring = false
    isCapturing = false
    reconfigurationStartedAt = nil
    unregisterActiveCapture()
    let died = onCaptureDied
    DispatchQueue.main.async { died?() }
  }

  /// Puts a never-started service into the mid-reconfiguration state the HAL path reaches,
  /// so the give-up contract is testable without a physical input device.
  func enterReconfigurationForTesting() {
    isCapturing = true
    isReconfiguring = true
  }

  // MARK: - Static helpers for silent-mic fallback

  /// Return true if the given CoreAudio device transports over Bluetooth.
  /// Used by the silent-mic watchdog to decide whether a dead input stream
  /// is the known A2DP/HFP profile-conflict case on macOS.
  static func isBluetoothTransport(deviceID: AudioDeviceID) -> Bool {
    guard deviceID != kAudioObjectUnknown else { return false }
    var transport: UInt32 = 0
    var size = UInt32(MemoryLayout<UInt32>.size)
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioDevicePropertyTransportType,
      mScope: kAudioObjectPropertyScopeGlobal,
      mElement: kAudioObjectPropertyElementMain
    )
    let status = AudioObjectGetPropertyData(deviceID, &address, 0, nil, &size, &transport)
    guard status == noErr else { return false }
    return transport == kAudioDeviceTransportTypeBluetooth
      || transport == kAudioDeviceTransportTypeBluetoothLE
  }

  /// True when the system's default OUTPUT device transports over Bluetooth.
  /// Opening a 16 kHz input on a BT device forces it from A2DP into HFP headset
  /// mode, which drops the OUTPUT rate to 16 kHz and chops streamed playback —
  /// so the realtime-hub PTT path captures from the built-in mic instead when
  /// this is true, keeping the BT output in A2DP.
  static func isDefaultOutputBluetooth() -> Bool {
    var deviceID = AudioDeviceID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioHardwarePropertyDefaultOutputDevice,
      mScope: kAudioObjectPropertyScopeGlobal,
      mElement: kAudioObjectPropertyElementMain
    )
    let status = AudioObjectGetPropertyData(
      AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &deviceID)
    guard status == noErr, deviceID != kAudioObjectUnknown else { return false }
    return isBluetoothTransport(deviceID: deviceID)
  }

  /// Locate the CoreAudio device ID of the built-in microphone (if present).
  /// Returns `nil` when no built-in input is available (e.g. desktop Mac without a mic).
  static func findBuiltInMicDeviceID() -> AudioDeviceID? {
    for id in audioDeviceIDs() where id != kAudioObjectUnknown {
      guard deviceHasInputChannels(id) else { continue }

      var transport: UInt32 = 0
      var tsize = UInt32(MemoryLayout<UInt32>.size)
      var taddr = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyTransportType,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
      )
      let status = AudioObjectGetPropertyData(id, &taddr, 0, nil, &tsize, &transport)
      if status == noErr, transport == kAudioDeviceTransportTypeBuiltIn {
        return id
      }
    }
    return nil
  }

  /// Return true if the device has at least one input channel.
  private static func deviceHasInputChannels(_ deviceID: AudioDeviceID) -> Bool {
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioDevicePropertyStreamConfiguration,
      mScope: kAudioDevicePropertyScopeInput,
      mElement: kAudioObjectPropertyElementMain
    )
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(deviceID, &address, 0, nil, &size) == noErr,
      size > 0
    else { return false }

    let raw = UnsafeMutableRawPointer.allocate(
      byteCount: Int(size),
      alignment: MemoryLayout<AudioBufferList>.alignment
    )
    defer { raw.deallocate() }
    let bufferList = raw.bindMemory(to: AudioBufferList.self, capacity: 1)
    guard AudioObjectGetPropertyData(deviceID, &address, 0, nil, &size, bufferList) == noErr else {
      return false
    }
    let buffers = UnsafeMutableAudioBufferListPointer(bufferList)
    for buffer in buffers where buffer.mNumberChannels > 0 {
      return true
    }
    return false
  }

  deinit {
    if isCapturing {
      removePropertyListeners()
      if let procID = ioProcID, deviceID != kAudioObjectUnknown {
        // Call the HAL teardown directly — do NOT `audioQueue.sync` here.
        // deinit can run *on* audioQueue (e.g. the last reference is released
        // inside an audioQueue block), and dispatching sync to the current
        // queue deadlocks. The object has no remaining references, so no
        // concurrent audioQueue work can touch it; these HAL calls are
        // thread-safe, so a direct call completes cleanup before deallocation
        // (which `audioQueue.async` could not guarantee).
        AudioDeviceStop(deviceID, procID)
        AudioDeviceDestroyIOProcID(deviceID, procID)
      }
      // Direct-teardown path only: after stopCapture() the queued audioQueue
      // block owns the release (by owner identity, surviving dealloc) and it
      // must not happen before AudioDeviceStop completes — unregistering here
      // in that case would mark the device free while its IOProc is alive.
      unregisterActiveCapture()
    }
  }
}

/// Speech for a test build without any microphone: `defaults write <bundle> testSpeechFile <path>`.
/// The file (48 kHz, one channel) is spoken from its modification date on, so `touch` says it again.
/// Every capture that is open then hears the same, and a faint noise the rest of the time.
final class TestSpeechFile: @unchecked Sendable {
  static let shared = TestSpeechFile()
  static let sampleRate = 48_000.0
  static var isOn: Bool { AppBuild.isNonProduction && !path.isEmpty }
  private static var path: String { UserDefaults.standard.string(forKey: "testSpeechFile") ?? "" }

  private let lock = NSLock()
  private var spoken: [Float] = []
  private var spokenFrom = 0.0
  private var lookedAt = 0.0

  func samples(at time: Double, count: Int) -> [Float] {
    lock.lock()
    defer { lock.unlock() }
    look(at: time)
    let first = Int(((time - spokenFrom) * Self.sampleRate).rounded())
    return (0..<count).map { offset in
      let index = first + offset
      let noise: Float = ((index / 24) & 1) == 0 ? 0.0006 : -0.0006
      return spoken.indices.contains(index) ? spoken[index] + noise : noise
    }
  }

  private func look(at time: Double) {
    guard abs(time - lookedAt) >= 0.1 else { return }
    lookedAt = time
    let url = URL(fileURLWithPath: Self.path)
    guard let attributes = try? FileManager.default.attributesOfItem(atPath: url.path),
      let from = (attributes[.modificationDate] as? Date)?.timeIntervalSince1970, from != spokenFrom
    else { return }
    spokenFrom = from
    spoken = []
    guard let file = try? AVAudioFile(forReading: url), file.processingFormat.sampleRate == Self.sampleRate,
      let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: AVAudioFrameCount(file.length)),
      (try? file.read(into: buffer)) != nil, let channel = buffer.floatChannelData?[0]
    else { return }
    spoken = Array(UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
    log("AudioCapture: Test speech file, \(spoken.count) frames")
  }
}
