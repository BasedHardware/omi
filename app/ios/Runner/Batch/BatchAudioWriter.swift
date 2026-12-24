import Foundation

/// Batch (offline) capture sink for iOS. When the user enables "batch mode",
/// incoming BLE audio is stored to local `.bin` files instead of being forwarded
/// to Dart for realtime transcription. Mirrors the Android `OmiBatchAudioWriter`.
///
/// On-disk format (what `POST /v2/sync-local-files` decodes):
///   [4-byte little-endian uint32 frame_length][frame bytes] ... repeated
/// File name: audio_omibatch_{codec}_{sampleRate}_{channel}_fs{frameSize}_{startSec}.bin
/// (the `omibatch` device marker distinguishes these from offline-sync WAL files,
/// which share this directory; the backend treats the device segment as a label.)
///
/// Hooked from `OmiBleManager.peripheral(_:didUpdateValueFor:)`. When it consumes a
/// packet it returns `true`, and the manager skips the Dart forward — so the Flutter
/// engine does no per-packet work (the iOS battery win).
///
/// File mechanics (durability, .part promotion, recovery) live in `BaseBatchAudioWriter`;
/// this class owns the notification-driven policy: config matching, mute/cut prefs,
/// per-device frame extraction, silence-gap finalize and wall-clock rotation.
final class OmiBatchAudioWriter: BaseBatchAudioWriter {
    static let shared = OmiBatchAudioWriter()
    private let defaults: UserDefaults
    private let decodeJSON: (Data) throws -> Any

    init(
        defaults: UserDefaults = .standard,
        decodeJSON: @escaping (Data) throws -> Any = { try JSONSerialization.jsonObject(with: $0) },
        clockMs: @escaping () -> Int64 = { CheckedIntegerConversion.epochMs() },
        gapMs: Int64 = 30_000,
        writeData: @escaping (FileHandle, Data) throws -> Void = { try $0.write(contentsOf: $1) }
    ) {
        self.defaults = defaults
        self.decodeJSON = decodeJSON
        self.clockMs = clockMs
        self.gapMs = gapMs
        super.init(tag: "BatchWriter", queueLabel: "com.omi.batchAudioWriter", recoveryPrefix: "audio_omibatch_", writeData: writeData)
    }

    // Policy state. `lastFrameMs` is queue-confined; the two flags below are only
    // touched on the BLE callback thread (same as before the base extraction).
    private var lastFrameMs: Int64 = 0
    private var wasEnabled = false
    private var diagLoggedMatch = false
    // BLE callback-thread confined, like wasEnabled. Read preferences each time
    // so setting changes apply immediately; decode only when their values change.
    private var cachedRawConfig: String?
    private var cachedDirectory: String?
    private var cachedConfig: Config?

    private let clockMs: () -> Int64
    private let maxFileBytes: Int64 = 32 * 1024 * 1024 // ~32 MB per file
    private let maxFileSeconds: Int64 = 900 // 15 min per file
    // A file ends this long after the device's last packet. The gap used to be noticed only when
    // the next packet arrived, so a finished recording stayed an unfinalized .part (never synced)
    // until the next sound; a timer on `queue` now closes it on time.
    private let gapMs: Int64
    private var gapCheckArmed = false

    private struct Config {
        let deviceId: String
        let codec: String
        let sampleRate: Int
        let serviceUuid: String
        let characteristicUuid: String
        let deviceType: String
        let dir: String
    }

    // BLE and method-channel calls arrive on main. Park writes must finish
    // before returning true: the caller still owns the original packet on error.
    private let parkAdmission = CaptureAdmissionPolicyDecoder()
    private var park: Config?
    private var upload: [String: Any]?
    private var parkedFiles: [URL] = []
    private var sttSnapshot: String?

    func enterLockedPark(_ args: [String: Any]) -> Bool {
        guard park == nil, let uid = args["uid"] as? String, !uid.isEmpty,
              let recording = args["recordingSessionId"] as? String, !recording.isEmpty,
              let dir = args["dir"] as? String, !dir.isEmpty,
              let config = parseConfig(args, dir: dir), config.deviceType == "omi",
              ["opus", "opus_fs320"].contains(config.codec), config.sampleRate == 16000 else { return false }
        sttSnapshot = defaults.string(forKey: "flutter.customSttConfig")
        if let raw = sttSnapshot, !raw.isEmpty {
            guard let stt = try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any],
                  stt["provider"] as? String == "omi" else { return false }
        }
        guard permitsPark(uid) else { return false }
        queue.sync {
            closeCurrentLocked("park_enter")
            upload = args
            upload?["sttSnapshot"] = sttSnapshot
            park = config
        }
        wasEnabled = false
        return true
    }

    private func permitsPark(_ uid: String) -> Bool {
        defaults.string(forKey: "flutter.uid") == uid &&
            !defaults.bool(forKey: "flutter.batchModeEnabled") &&
            !defaults.bool(forKey: "flutter.onDeviceOverflowActive") &&
            defaults.object(forKey: "flutter.autoSyncOfflineRecordings") as? Bool != false &&
            defaults.string(forKey: "flutter.customSttConfig") == sttSnapshot
    }

    func exitLockedPark() -> [URL] {
        queue.sync {
            if park != nil { closeCurrentLocked("park_exit") }
            park = nil
            upload = nil
            defer { parkedFiles.removeAll() }
            return parkedFiles
        }
    }

    var lockedParkActive: Bool { park != nil }

    override func onFinalizedLocked(_ file: URL, reason: String) {
        guard let upload else { return super.onFinalizedLocked(file, reason: reason) }
        parkedFiles.append(file)
        // On exit Dart takes the tail directly, including an End checkpoint.
        if reason != "park_exit", reason != "write_error",
           let uid = upload["uid"] as? String, permitsPark(uid) {
            OmiLockedParkUploader.shared.enqueue(file, config: upload)
        }
    }

    /// Returns true if the packet was consumed for batch capture (caller must then
    /// skip forwarding it to Dart). Returns false to let realtime forwarding proceed.
    @discardableResult
    func handle(peripheralUuid: String, serviceUuid: String, characteristicUuid: String, value: Data) -> Bool {
        if let config = park, config.deviceId == peripheralUuid.lowercased(),
           config.serviceUuid == serviceUuid.lowercased(), config.characteristicUuid == characteristicUuid.lowercased() {
            let consumed = queue.sync {
                guard let uid = upload?["uid"] as? String, permitsPark(uid) else { return false }
                let admission = CaptureAdmissionPolicy.load(from: defaults, decoder: parkAdmission)
                if admission.muted { touchKeepAlive(); return true }
                let frames = transformFrames(deviceType: config.deviceType, value: value)
                return frames.isEmpty || writeFrames(frames, config: config, admittedRevision: admission.revision)
            }
            if consumed { return true }
            NSLog("[LockedPark] native admission or write failed, resuming normal route")
            queue.sync {
                closeCurrentLocked("park_exit")
                park = nil
                upload = nil
            }
        }
        guard let config = loadConfig() else {
            // Offline mode is off (the common case). Finalize an in-progress file only on the
            // enabled->disabled edge — never schedule per-packet work on the BLE hot path.
            if wasEnabled {
                wasEnabled = false
                stop("disabled")
            }
            return false
        }
        wasEnabled = true
        guard config.deviceType != "limitless" else { return false } // LimitlessFlashDrainEngine owns that device
        guard config.deviceId == peripheralUuid.lowercased() else { return false }
        guard config.serviceUuid == serviceUuid.lowercased(),
            config.characteristicUuid == characteristicUuid.lowercased() else { return false }

        if !diagLoggedMatch {
            diagLoggedMatch = true
            NSLog("[BatchWriter] matched audio characteristic — batch capture active (device=\(peripheralUuid), dir=\(config.dir))")
        }

        let admission = CaptureAdmissionPolicy.load(from: defaults)
        // Muted: drop the packet but keep the open file's gap timer alive so unmute
        // resumes the same recording instead of starting a new one. This check is
        // deliberately native so it still applies when Dart is suspended.
        if admission.muted {
            queue.async { self.touchKeepAlive() }
            return true
        }
        let d = defaults
        // Manual "New recording": finalize the current file now; this packet opens a fresh one.
        if d.bool(forKey: "flutter.batchCutRequested") {
            d.set(false, forKey: "flutter.batchCutRequested")
            stop("manual")
        }

        let frames = transformFrames(deviceType: config.deviceType, value: value)
        if !frames.isEmpty {
            let admittedRevision = admission.revision
            queue.async { self.writeFrames(frames, config: config, admittedRevision: admittedRevision) }
        }
        // Audio packet on the configured characteristic: consume it (do not forward
        // to Dart) even if it carried no payload, to keep the engine idle.
        return true
    }

    // MARK: - Writing (on `queue`)

    /// Keep the open file's gap timer fresh while muted so unmute resumes it.
    private func touchKeepAlive() {
        if isOpen {
            lastFrameMs = clockMs()
        }
    }

    /// One pending check at a time, so a stream of packets schedules nothing per packet.
    private func armGapCheck(afterMs: Int64) {
        guard !gapCheckArmed else { return }
        gapCheckArmed = true
        queue.asyncAfter(deadline: .now() + .milliseconds(Int(afterMs))) { [weak self] in
            guard let self else { return }
            self.gapCheckArmed = false
            guard self.isOpen, self.lastFrameMs > 0 else { return }
            let now = self.clockMs()
            let idle = now - self.lastFrameMs
            let untilCut = self.park == nil ? Int64.max : (self.currentStartSec + 150) * 1000 - now
            if untilCut <= 0 {
                self.closeCurrentLocked("rotate")
            } else if idle >= self.gapMs {
                self.closeCurrentLocked("gap")
            } else {
                self.armGapCheck(afterMs: min(untilCut, self.gapMs - idle))
            }
        }
    }

    @discardableResult
    private func writeFrames(_ frames: [Data], config: Config, admittedRevision: Int64) -> Bool {
        // The callback may have queued work before a mute, unmute, or mode
        // transition. Retire that work before it can rotate/open a file.
        let admission = CaptureAdmissionPolicy.load(from: defaults, decoder: parkAdmission)
        guard admission.permits(admittedRevision: admittedRevision) else {
            if admission.muted { touchKeepAlive() }
            return true
        }
        let nowMs = clockMs()

        // Gap finalize: a pause longer than gapMs starts a new file (so the
        // backend places resumed audio as a separate conversation). The timer
        // normally closes it first; this catches a check that has not run yet.
        if isOpen, lastFrameMs > 0, nowMs - lastFrameMs > gapMs {
            closeCurrentLocked("gap")
        }
        // Rotation: bound file size/duration (between packets, never mid-packet).
        if isOpen, currentBytes >= maxFileBytes || (nowMs / 1000 - currentStartSec) >= (park == nil ? maxFileSeconds : 150) {
            closeCurrentLocked("rotate")
        }

        if !isOpen {
            let startSec = nowMs / 1000
            let frameSize = config.codec == "opus_fs320" ? 320 : 160
            // Tag the device segment as `omibatch` so the Dart scanner can tell batch
            // recordings apart from offline-sync WAL flushes, which share this directory
            // and the same audio_*.bin naming. The backend ignores this segment; keep it
            // in sync with Dart's `batchRecordingDevice`.
            var marker = defaults.bool(forKey: "flutter.onDeviceOverflowActive") ? "omibatchoverflow" : "omibatch"
            if park != nil { marker = "omibatchpark" + UUID().uuidString.replacingOccurrences(of: "-", with: "") }
            let name = "audio_\(marker)_\(config.codec)_\(config.sampleRate)_1_fs\(frameSize)_\(startSec).bin.\(partSuffix)"
            if let upload {
                let owner = ["uid": upload["uid"], "recordingSessionId": upload["recordingSessionId"]]
                let file = URL(fileURLWithPath: config.dir).appendingPathComponent(name).deletingPathExtension()
                do {
                    try SafeJSON.data(withJSONObject: owner).write(to: file.appendingPathExtension("park.json"), options: .atomic)
                } catch { return false }
            }
            guard openLocked(dirPath: config.dir, fileName: name, startSec: startSec, nowMs: nowMs) else {
                return false
            }
        }

        // Re-read at the actual write boundary. A policy revision change while
        // the queue was opening/rotating a file retires the queued packet too.
        let writeAdmission = CaptureAdmissionPolicy.load(from: defaults, decoder: parkAdmission)
        guard writeAdmission.permits(admittedRevision: admittedRevision) else {
            if writeAdmission.muted { touchKeepAlive() }
            return true
        }
        guard writeFramesLocked(frames) else { return false }

        lastFrameMs = nowMs
        armGapCheck(afterMs: gapMs)
        maybeFsyncLocked(nowMs: nowMs)
        return true
    }

    override func onClosedLocked() {
        lastFrameMs = 0
    }

    override func onOpenedLocked(_ partURL: URL) {
        if let upload {
            if let location = upload["geolocation"], let data = try? SafeJSON.data(withJSONObject: location) {
                persistRecordingGeolocationSidecar(rawGeolocation: String(data: data, encoding: .utf8),
                                                   audioURL: partURL.deletingPathExtension())
            }
            return
        }
        guard let geolocationJSON = recordingGeolocationJSON(fromDefaultsKey: "flutter.nativeBleStreamConfig") else { return }
        persistRecordingGeolocationSidecar(
            rawGeolocation: geolocationJSON,
            audioURL: partURL.deletingPathExtension()
        )
    }

    // MARK: - Frame extraction (mirrors Android transformFrames)

    private func transformFrames(deviceType: String, value: Data) -> [Data] {
        switch deviceType {
        case "omi", "openglass":
            return value.count <= 3 ? [] : [value.subdata(in: 3 ..< value.count)]
        case "friendPendant":
            if value.count <= 5 { return [] }
            let payload = value.subdata(in: 0 ..< (value.count - 5))
            var frames: [Data] = []
            var offset = 0
            while offset + 30 <= payload.count {
                frames.append(payload.subdata(in: offset ..< (offset + 30)))
                offset += 30
            }
            return frames
        default:
            return []
        }
    }

    // MARK: - Config

    private func loadConfig() -> Config? {
        let d = defaults
        guard d.bool(forKey: "flutter.batchModeEnabled") || d.bool(forKey: "flutter.onDeviceOverflowActive") else { return nil }
        guard let dir = d.string(forKey: "flutter.batchAudioDir"), !dir.isEmpty else { return nil }
        guard let raw = d.string(forKey: "flutter.nativeBleStreamConfig") else { return nil }
        if raw == cachedRawConfig, dir == cachedDirectory { return cachedConfig }
        cachedRawConfig = raw
        cachedDirectory = dir
        cachedConfig = nil // Invalid replacements must never reuse a previous route.
        guard let data = raw.data(using: .utf8),
            let json = try? decodeJSON(data) as? [String: Any] else { return nil }
        cachedConfig = parseConfig(json, dir: dir)
        return cachedConfig
    }

    private func parseConfig(_ json: [String: Any], dir: String) -> Config? {
        guard let deviceId = json["deviceId"] as? String, !deviceId.isEmpty,
            let serviceUuid = json["serviceUuid"] as? String, !serviceUuid.isEmpty,
            let charUuid = json["characteristicUuid"] as? String, !charUuid.isEmpty else { return nil }
        let config = Config(
            deviceId: deviceId.lowercased(),
            codec: (json["codec"] as? String) ?? "opus",
            sampleRate: (json["sampleRate"] as? Int) ?? 16000,
            serviceUuid: serviceUuid.lowercased(),
            characteristicUuid: charUuid.lowercased(),
            deviceType: (json["deviceType"] as? String) ?? "omi",
            dir: dir
        )
        return config
    }
}
