import Foundation

/// Batch (offline) capture sink for iOS. When the user enables "batch mode",
/// incoming BLE audio is stored to local `.bin` files instead of being forwarded
/// to Dart for realtime transcription. Mirrors the Android `OmiBatchAudioWriter`.
///
/// On-disk format (what `POST /v2/sync-local-files` decodes):
///   [4-byte little-endian uint32 frame_length][frame bytes] ... repeated
/// File name: audio_omibatch_{codec}_{sampleRate}_{channel}_fs{frameSize}_{startSec}_{cutID}_{startSec}.bin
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
    private let uploader: OmiLockedParkUploader
    private let preferences: DefaultsSnapshot<Preferences>

    /// Everything the packet path reads from UserDefaults. The process mute latch is not
    /// here: `CaptureAdmissionPolicy.latched()` applies it on every packet.
    private struct Preferences {
        let uid: String?
        let batchMode: Bool
        let overflow: Bool
        let autoSync: Bool
        let sttConfig: String?
        let batchDir: String?
        let streamConfig: String?
        let cutRequested: Bool
        let policy: CaptureAdmissionPolicy

        init(_ defaults: UserDefaults) {
            uid = defaults.string(forKey: "flutter.uid")
            batchMode = defaults.bool(forKey: "flutter.batchModeEnabled")
            overflow = defaults.bool(forKey: "flutter.onDeviceOverflowActive")
            autoSync = defaults.object(forKey: "flutter.autoSyncOfflineRecordings") as? Bool != false
            sttConfig = defaults.string(forKey: "flutter.customSttConfig")
            batchDir = defaults.string(forKey: "flutter.batchAudioDir")
            streamConfig = defaults.string(forKey: "flutter.nativeBleStreamConfig")
            cutRequested = defaults.bool(forKey: "flutter.batchCutRequested")
            policy = CaptureAdmissionPolicy.durablePolicy(from: defaults)
        }
    }

    init(
        defaults: UserDefaults = .standard,
        decodeJSON: @escaping (Data) throws -> Any = { try JSONSerialization.jsonObject(with: $0) },
        clockMs: @escaping () -> Int64 = { CheckedIntegerConversion.epochMs() },
        gapMs: Int64 = 30_000,
        uploader: OmiLockedParkUploader = .shared,
        writeData: @escaping (FileHandle, Data) throws -> Void = { try $0.write(contentsOf: $1) }
    ) {
        self.defaults = defaults
        self.decodeJSON = decodeJSON
        self.clockMs = clockMs
        self.gapMs = gapMs
        self.uploader = uploader
        preferences = DefaultsSnapshot(defaults: defaults, read: Preferences.init)
        super.init(tag: "BatchWriter", queueLabel: "com.omi.batchAudioWriter", recoveryPrefix: "audio_omibatch_", writeData: writeData)
    }

    // Policy state. `lastFrameMs` is queue-confined; the two flags below are only
    // touched on the BLE callback thread (same as before the base extraction).
    private var lastFrameMs: Int64 = 0
    private var wasEnabled = false
    private var diagLoggedMatch = false
    // BLE callback-thread confined, like wasEnabled. Decode only when the values change.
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
    private var park: Config?
    private var upload: [String: Any]?
    private var parkedFiles: [URL] = []
    private var sttSnapshot: String?
    // Pendant ring identity for the cut sidecars. The epoch names one Dart connection.
    private var parkRingId: Int64?
    private var parkRingEpoch: Int64?
    private var parkCut = ParkCut()

    /// What the open park cut holds, in the 16-bit packet numbers of the live audio header.
    /// Dart proves the cut against the pendant ring with it; a gap makes
    /// `count` disagree with `first...last`.
    private struct ParkCut {
        // The Dart intake refuses a sidecar over 4096 bytes. 64 marks stay well under it.
        static let maxMarks = 64
        var first: Int?
        var last: Int?
        var count = 0
        var marks: [(seq: Int64, packet: Int)] = []

        mutating func wrote(_ packet: Int) {
            first = first ?? packet
            last = packet
            count += 1
        }

        mutating func observed(seq: Int64, packet: Int) {
            if let latest = marks.last, latest.seq >= seq { return }
            marks.append((seq, packet))
            // Thin evenly, keeping the first and the newest: any two marks still bound a range.
            if marks.count > Self.maxMarks {
                marks = marks.enumerated().filter { $0.offset % 2 == 0 }.map { $0.element }
            }
        }
    }

    /// The pendant's own ring holds a second copy of parked audio, so a crash costs a re-read.
    override var fsyncIntervalMs: Int64 { park == nil ? super.fsyncIntervalMs : 15_000 }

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
            parkRingId = (args["ringId"] as? NSNumber)?.int64Value
            parkRingEpoch = (args["ringEpoch"] as? NSNumber)?.int64Value
            park = config
        }
        wasEnabled = false
        return true
    }

    private func permitsPark(_ uid: String) -> Bool {
        let current = preferences.value
        return current.uid == uid && !current.batchMode && !current.overflow && current.autoSync &&
            current.sttConfig == sttSnapshot
    }

    func exitLockedPark() -> [URL] {
        let files: [URL] = queue.sync {
            if park != nil { closeCurrentLocked("park_exit") }
            park = nil
            upload = nil
            defer { parkedFiles.removeAll() }
            return parkedFiles
        }
        // After the last enqueue above: Dart owns every cut without a receipt from here on.
        uploader.endPark()
        return files
    }

    /// The process is about to end. Seal the open file so Dart finds a finished recording.
    func finishForTermination() {
        queue.sync { closeCurrentLocked("terminate") }
    }

    override func stop(_ reason: String) {
        queue.async {
            self.closeCurrentLocked(reason)
            // Marks and packet numbers of the next link do not belong to this Dart epoch.
            if reason == "disconnected" { self.parkRingEpoch = nil }
        }
    }

    /// NOTIFY_LIVE_MARK: [0x06][ring_id u64 BE][ring_seq u64 BE][live_index u16 BE].
    func observeLiveMark(peripheralUuid: String, value: Data) {
        guard park?.deviceId == peripheralUuid.lowercased(), value.count >= 19, value.first == 0x06 else { return }
        func integer(_ range: Range<Int>) -> UInt64 {
            value.dropFirst(range.lowerBound).prefix(range.count).reduce(0) { $0 << 8 | UInt64($1) }
        }
        // Dart reads the same 64 bits as a signed integer.
        let ring = Int64(bitPattern: integer(1..<9))
        let seq = Int64(bitPattern: integer(9..<17))
        let packet = Int(integer(17..<19))
        queue.sync {
            guard isOpen, parkRingId == nil || parkRingId == ring else { return }
            parkRingId = ring
            parkCut.observed(seq: seq, packet: packet)
        }
    }

    private func writeParkStamp(for audio: URL) throws {
        guard let upload, let park else { return }
        var stamp: [String: Any] = ["deviceId": upload["deviceId"] as? String ?? park.deviceId]
        stamp["uid"] = upload["uid"] as? String
        if let recording = upload["recordingSessionId"] as? String {
            stamp["recordingSessionId"] = recording
        } else {
            stamp["postHandoff"] = true
        }
        stamp["ringId"] = parkRingId
        stamp["ringEpoch"] = parkRingEpoch
        if let first = parkCut.first, let last = parkCut.last {
            stamp["firstPacketNumber"] = first
            stamp["lastPacketNumber"] = last
            stamp["packetCount"] = parkCut.count
            // Present even when empty: the cut still links its neighbours into one run.
            stamp["liveMarks"] = parkCut.marks.map { ["seq": $0.seq, "packet": Int64($0.packet)] }
        }
        try SafeJSON.data(withJSONObject: stamp).write(to: audio.appendingPathExtension("park.json"), options: .atomic)
    }

    var lockedParkActive: Bool { park != nil }

    override func onFinalizedLocked(_ file: URL, reason: String) {
        guard let upload else { return super.onFinalizedLocked(file, reason: reason) }
        parkedFiles.append(file)
        do {
            try writeParkStamp(for: file)
        } catch {
            // The owner stamp from opening the cut remains; only the ring proof is missing.
            NSLog("[LockedPark] cut metadata write failed: \(type(of: error))")
        }
        // On exit Dart takes the tail directly, including an End checkpoint.
        if !["park_exit", "write_error", "terminate"].contains(reason),
           let uid = upload["uid"] as? String, permitsPark(uid) {
            uploader.enqueue(file, config: upload)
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
                let admission = preferences.value.policy.latched()
                if admission.muted { touchKeepAlive(); return true }
                let frames = transformFrames(deviceType: config.deviceType, value: value)
                return frames.isEmpty || writeFrames(frames, config: config, admittedRevision: admission.revision,
                                                     packet: Int(value[value.startIndex]) | Int(value[value.startIndex + 1]) << 8)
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

        let current = preferences.value
        let admission = current.policy.latched()
        // Muted: drop the packet but keep the open file's gap timer alive so unmute
        // resumes the same recording instead of starting a new one. This check is
        // deliberately native so it still applies when Dart is suspended.
        if admission.muted {
            queue.async { self.touchKeepAlive() }
            return true
        }
        // Manual "New recording": finalize the current file now; this packet opens a fresh one.
        if current.cutRequested {
            // omi-perf-allow: swift-userdefaults-write-on-main -- one flag, once per manual "New recording"
            defaults.set(false, forKey: "flutter.batchCutRequested")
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
    private func writeFrames(_ frames: [Data], config: Config, admittedRevision: Int64, packet: Int? = nil) -> Bool {
        // The callback may have queued work before a mute, unmute, or mode
        // transition. Retire that work before it can rotate/open a file.
        let admission = preferences.value.policy.latched()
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
            var marker = preferences.value.overflow ? "omibatchoverflow" : "omibatch"
            if park != nil { marker = "omibatchpark" + UUID().uuidString.replacingOccurrences(of: "-", with: "") }
            // Older readers take the timestamp after the frame size, others take
            // the last token. Keep both positions. Park has its own unique marker.
            let cut = park == nil ? "_\(startSec)_" + UUID().uuidString.replacingOccurrences(of: "-", with: "") : ""
            let name = "audio_\(marker)_\(config.codec)_\(config.sampleRate)_1_fs\(frameSize)\(cut)_\(startSec).bin.\(partSuffix)"
            if upload != nil {
                let file = URL(fileURLWithPath: config.dir).appendingPathComponent(name).deletingPathExtension()
                do { try writeParkStamp(for: file) } catch { return false }
            }
            guard openLocked(dirPath: config.dir, fileName: name, startSec: startSec, nowMs: nowMs) else {
                return false
            }
        }

        // Check again at the actual write boundary. A policy revision change while
        // the queue was opening/rotating a file retires the queued packet too.
        let writeAdmission = preferences.value.policy.latched()
        guard writeAdmission.permits(admittedRevision: admittedRevision) else {
            if writeAdmission.muted { touchKeepAlive() }
            return true
        }
        guard writeFramesLocked(frames) else { return false }
        if park != nil, let packet { parkCut.wrote(packet) }

        lastFrameMs = nowMs
        armGapCheck(afterMs: gapMs)
        maybeFsyncLocked(nowMs: nowMs)
        return true
    }

    override func onClosedLocked() {
        // Only the handoff cut can overlap live capture. Its queued uploads retain
        // the original value snapshot, even if the next cut opens before a retry.
        upload?["recordingSessionId"] = nil
        lastFrameMs = 0
        parkCut = ParkCut()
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
        let current = preferences.value
        guard current.batchMode || current.overflow else { return nil }
        guard let dir = current.batchDir, !dir.isEmpty else { return nil }
        guard let raw = current.streamConfig else { return nil }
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
