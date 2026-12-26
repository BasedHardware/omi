import Foundation

/// Free space on a volume. Counting purgeable space asks the CacheDelete service, so that
/// happens only when the plain figure is close to the floors that stop capture or start cleanup.
enum OmiFreeDiskSpace {
    static let nearFloorBytes: Int64 = 4 * 1024 * 1024 * 1024

    /// Call off the main thread.
    static func bytes(at url: URL) -> Int64? {
        // omi-perf-allow: swift-sync-disk-space-on-main -- both callers run on a utility queue
        let plain = (try? url.resourceValues(forKeys: [.volumeAvailableCapacityKey]))?.volumeAvailableCapacity
        if let plain, Int64(plain) >= nearFloorBytes { return Int64(plain) }
        // omi-perf-allow: swift-sync-disk-space-on-main -- both callers run on a utility queue
        let withPurgeable = try? url.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        return withPurgeable?.volumeAvailableCapacityForImportantUsage ?? plain.map(Int64.init)
    }
}

/// Preferences read on every BLE packet, re-read only after a defaults write.
/// `didChangeNotification` is posted synchronously on the writing thread, so a
/// reader that runs after a write in this process always sees that write.
final class DefaultsSnapshot<Value> {
    private let defaults: UserDefaults
    private let read: (UserDefaults) -> Value
    private let lock = NSLock()
    private var revision = 0
    private var cached: (revision: Int, value: Value)?
    private var observer: NSObjectProtocol?

    init(defaults: UserDefaults, read: @escaping (UserDefaults) -> Value) {
        self.defaults = defaults
        self.read = read
        observer = NotificationCenter.default.addObserver(
            forName: UserDefaults.didChangeNotification, object: nil, queue: nil
        ) { [weak self] _ in self?.invalidate() }
    }

    deinit { observer.map(NotificationCenter.default.removeObserver) }

    var value: Value {
        lock.lock()
        let current = revision
        if let cached, cached.revision == current {
            lock.unlock()
            return cached.value
        }
        lock.unlock()
        // Read outside the lock. A write that lands meanwhile moves the revision,
        // so this value is used once and never served as current afterwards.
        let fresh = read(defaults)
        lock.lock()
        cached = (current, fresh)
        lock.unlock()
        return fresh
    }

    private func invalidate() {
        lock.lock()
        revision &+= 1
        lock.unlock()
    }
}

/// The persistent capture authorization shared by every live native batch sink.
///
/// Flutter writes this as JSON so native capture can continue making the
/// admission decision while the Flutter engine is suspended or gone. A
/// revision is stamped onto work admitted by a callback and checked again at
/// the write boundary; this retires audio that was queued before a mute or
/// policy transition became visible.
struct CaptureAdmissionPolicy: Equatable {
    static let defaultsKey = "flutter.capturePolicy"

    enum ProcessUpdateResult: Equatable {
        case applied
        case stale(currentRevision: Int64)
        case persistenceNotReady
    }

    let muted: Bool
    let revision: Int64

    // Native callbacks may arrive while Flutter is suspended, so this latch
    // is process-scoped and protected independently of UserDefaults. It is
    // reset only when the process exits; durable preferences initialize a new
    // process.
    private static let processLock = NSLock()
    private static var processLatch: CaptureAdmissionPolicy?
    // Decode memo for callers without their own decoder (writer, connect
    // gate). It caches parsing only, never authorization: every load still
    // reads the current defaults value, and only an exact string match skips
    // the JSON decode. Guarded by processLock, never held across a decode.
    private static var sharedRaw: String?
    private static var sharedPolicy: CaptureAdmissionPolicy?
    private static var sharedDecodes = 0

    /// Resolve the canonical policy, with a conservative compatibility path
    /// for clients that have not started writing it yet. Once the canonical
    /// key exists, every malformed or unsupported value denies new capture.
    static func load(from defaults: UserDefaults, decoder: CaptureAdmissionPolicyDecoder? = nil) -> CaptureAdmissionPolicy {
        durablePolicy(from: defaults, decoder: decoder).latched()
    }

    /// This durable policy under the current process mute latch. Callers that cache the
    /// durable value still call this for every packet.
    func latched() -> CaptureAdmissionPolicy {
        Self.processLock.lock()
        defer { Self.processLock.unlock() }
        // A native mute remains authoritative until an explicit unmute command
        // is accepted. This covers a failed SharedPreferences write: the old
        // durable value may still be unmuted while this process remains muted.
        if let latch = Self.processLatch, latch.muted {
            return CaptureAdmissionPolicy(muted: true, revision: max(latch.revision, revision))
        }
        // The latch is deny-only. When it is clear, the durable preference
        // remains authoritative, including malformed/muted fail-closed state.
        return self
    }

    /// Apply a process-lifetime native transition. Mute is applied before the
    /// caller persists to UserDefaults. Unmute is released only when the
    /// durable canonical value already matches the requested revision.
    static func applyProcessUpdate(
        muted: Bool,
        revision: Int64,
        defaults: UserDefaults
    ) -> ProcessUpdateResult {
        let durable = durablePolicy(from: defaults)
        processLock.lock()
        defer { processLock.unlock() }

        let currentRevision = max(processLatch?.revision ?? 0, durable.revision)
        guard revision >= currentRevision else {
            return .stale(currentRevision: currentRevision)
        }
        if !muted, durable != CaptureAdmissionPolicy(muted: false, revision: revision) {
            return .persistenceNotReady
        }
        processLatch = CaptureAdmissionPolicy(muted: muted, revision: revision)
        return .applied
    }

    /// Returns the native high-water revision for a Flutter engine recreated
    /// without restarting the process.
    static func currentProcessRevision() -> Int64 {
        processLock.lock()
        defer { processLock.unlock() }
        return processLatch?.revision ?? 0
    }

    /// Strictly decode the integer revision supplied over a Flutter channel.
    /// NSNumber's boolean representation is intentionally rejected.
    static func channelRevision(_ value: Any?) -> Int64? {
        guard let number = value as? NSNumber else { return nil }
        switch String(cString: number.objCType) {
        case "s", "i", "l", "q":
            return number.int64Value
        case "S", "I", "L", "Q":
            let unsigned = number.uint64Value
            return unsigned <= UInt64(Int64.max) ? Int64(unsigned) : nil
        default:
            return nil
        }
    }

    /// Test-only reset for the process-scoped state.
    static func resetProcessLatchForTesting() {
        processLock.lock()
        processLatch = nil
        sharedRaw = nil
        sharedPolicy = nil
        sharedDecodes = 0
        processLock.unlock()
    }

    /// Test-only count of canonical decodes done by the shared memo.
    static func sharedDecodeCountForTesting() -> Int {
        processLock.lock()
        defer { processLock.unlock() }
        return sharedDecodes
    }

    static func durablePolicy(from defaults: UserDefaults, decoder: CaptureAdmissionPolicyDecoder? = nil) -> CaptureAdmissionPolicy {
        let value = defaults.object(forKey: defaultsKey)
        guard value != nil else {
            return CaptureAdmissionPolicy(
                muted: defaults.bool(forKey: "flutter.deviceMuted") || defaults.bool(forKey: "flutter.batchMuted"),
                revision: 0
            )
        }

        guard let raw = value as? String else { return CaptureAdmissionPolicy(muted: true, revision: 0) }
        if let decoder { return decoder.decode(raw) }
        return sharedDecode(raw)
    }

    /// Exact-string memo of `decodeCanonical`; a changed, malformed or
    /// oversized value always decodes again (and fails closed).
    private static func sharedDecode(_ raw: String) -> CaptureAdmissionPolicy {
        processLock.lock()
        if sharedRaw == raw, let cached = sharedPolicy {
            processLock.unlock()
            return cached
        }
        processLock.unlock()
        let decoded = decodeCanonical(raw)
        processLock.lock()
        defer { processLock.unlock() }
        sharedDecodes += 1
        // Do not retain an arbitrarily large malformed preference on the hot path.
        if raw.utf8.count <= 4_096 {
            sharedRaw = raw
            sharedPolicy = decoded
        } else {
            sharedRaw = nil
            sharedPolicy = nil
        }
        return decoded
    }

    static func decodeCanonical(_ raw: String) -> CaptureAdmissionPolicy {
        guard let data = raw.data(using: .utf8),
              !data.isEmpty,
              data.count <= 4_096,
              let json = try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]),
              let object = json as? [String: Any],
              Set(object.keys) == Set(["version", "revision", "muted"]),
              let version = strictInteger(object["version"]),
              version == 1,
              let revision = strictInteger(object["revision"]),
              revision >= 0,
              let muted = strictBoolean(object["muted"]) else {
            // A present-but-invalid canonical policy must never reopen the
            // microphone or BLE sink through a legacy boolean.
            return CaptureAdmissionPolicy(muted: true, revision: 0)
        }
        return CaptureAdmissionPolicy(muted: muted, revision: revision)
    }

    /// Whether work admitted under `admittedRevision` may cross the native
    /// write boundary under the current policy.
    func permits(admittedRevision: Int64) -> Bool {
        !muted && revision == admittedRevision
    }

    private static func strictInteger(_ value: Any?) -> Int64? {
        guard let number = value as? NSNumber, String(cString: number.objCType) == "q" else { return nil }
        return number.int64Value
    }

    private static func strictBoolean(_ value: Any?) -> Bool? {
        guard let number = value as? NSNumber, String(cString: number.objCType) == "c" else { return nil }
        return number.boolValue
    }
}

/// Memoizes decoding, never authorization. Queue-confined to its reader (the
/// BLE manager's main queue). Each load still reads the current defaults value
/// and checks the process mute latch. Exact string equality also invalidates
/// malformed values and changes that accidentally reuse a revision.
final class CaptureAdmissionPolicyDecoder {
    private var raw: String?
    private var policy: CaptureAdmissionPolicy?
    private let parse: (String) -> CaptureAdmissionPolicy

    init(parse: @escaping (String) -> CaptureAdmissionPolicy = CaptureAdmissionPolicy.decodeCanonical) {
        self.parse = parse
    }

    func decode(_ value: String) -> CaptureAdmissionPolicy {
        if raw == value, let policy { return policy }
        let decoded = parse(value)
        // Do not retain an arbitrarily large malformed preference on the hot path.
        if value.utf8.count <= 4_096 {
            raw = value
            policy = decoded
        } else {
            raw = nil
            policy = nil
        }
        return decoded
    }
}

/// Who was signed in when a native recording began. Stored beside the audio under its final name,
/// so the rename and a killed app keep it. The Dart intake (`legacy_recording_owners.dart`) gives
/// the recording to this account and to no other.
enum NativeRecordingOwner {
    static func stamp(_ audio: URL) -> URL { URL(fileURLWithPath: audio.path + ".owner.json") }

    /// Nil when the recording names no owner.
    static func read(_ audio: URL) -> String? {
        guard let data = try? Data(contentsOf: stamp(audio)),
              // omi-perf-allow: swift-sync-json-on-main -- a few bytes, on the writer queue when a file opens or is recovered
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let uid = json["uid"] as? String, !uid.isEmpty else { return nil }
        return uid
    }

    /// Durably names `uid` as the owner of `audio`, unless it has one. With nobody signed in, or when
    /// the stamp cannot be written, the audio is still recorded and names no owner.
    static func write(_ audio: URL, uid: String?) {
        guard let uid, !uid.isEmpty, read(audio) == nil else { return }
        let url = stamp(audio)
        do {
            // omi-perf-allow: swift-sync-json-on-main -- a few bytes, on the writer queue once per file
            try SafeJSON.data(withJSONObject: ["uid": uid]).write(to: url)
            let handle = try FileHandle(forWritingTo: url)
            defer { try? handle.close() }
            try handle.synchronize()
        } catch {
            NSLog("[BatchWriter] owner stamp failed: \(type(of: error))")
            try? FileManager.default.removeItem(at: url)
        }
    }
}

/// Shared file mechanics for native batch (offline) capture sinks. Subclasses decide
/// *policy* — which frames to write, file naming, and when to rotate/finalize — while
/// this base owns the *mechanics* every sink must get right identically:
///
///  - length-prefixed frame layout: [4-byte LE uint32 frame_length][frame bytes] ...
///  - writing to a `.bin.part` file, atomically renamed to `.bin` on finalize so the
///    Dart scanner (which only ingests `*.bin`) never sees a half-written file
///  - periodic fsync for crash durability, plus an explicit fsync barrier
///  - stale `.bin.part` recovery after a crashed process
///  - the owner stamp written beside each file before its first byte (`NativeRecordingOwner`)
///  - free-space guard (pause + `flutter.batchStorageFull` flag instead of failing)
///  - `onBatchRecordingFinalized` Pigeon notify so the recordings list rescans
///
/// Implementations: `OmiBatchAudioWriter` (BLE-notification-driven, wall-clock files)
/// and `LimitlessBatchAudioWriter` (flash-drain-driven, pendant-timestamped files).
/// All state is confined to `queue`; primitives must only be called on it.
class BaseBatchAudioWriter {
    let queue: DispatchQueue
    private let tag: String
    private let recoveryPrefix: String
    private let writeData: (FileHandle, Data) throws -> Void

    // Active-file state (only touched on `queue`).
    private var fileHandle: FileHandle?
    private var currentURL: URL?
    private var currentOwner: String?
    private(set) var currentStartSec: Int64 = 0
    private(set) var currentBytes: Int64 = 0
    private(set) var currentFrames: Int64 = 0
    private var lastFsyncMs: Int64 = 0
    private var storageFull = false
    private var recovered = false
    private var closeSyncFailed = false

    /// Longest stretch of written audio a crash may lose. Subclasses may relax it
    /// while another device still holds the same audio.
    var fsyncIntervalMs: Int64 { 2_000 }
    private let minFreeBytes: Int64 = 200 * 1024 * 1024 // stop below 200 MB free
    let partSuffix = "part"

    /// `queue` lets a caller share an existing serial queue instead of owning one:
    /// the phone-mic writer runs on the controller's audio queue so encode+write
    /// stay on a single queue and `audioQueue.sync {}` genuinely drains pending
    /// writes. When nil (the BLE subclasses) the writer creates its own.
    init(
        tag: String, queueLabel: String, recoveryPrefix: String, queue: DispatchQueue? = nil,
        writeData: @escaping (FileHandle, Data) throws -> Void = { try $0.write(contentsOf: $1) }
    ) {
        self.tag = tag
        // BLE batch and flash-drain writes are background file IO. Utility QoS
        // keeps them off performance cores. Callers that pass a queue (phone-mic
        // capture) keep that queue's class. Frames are enqueued, not dropped.
        self.queue = queue ?? DispatchQueue(label: queueLabel, qos: .utility)
        self.recoveryPrefix = recoveryPrefix
        self.writeData = writeData
    }

    /// Whether a part file is currently open (only meaningful on `queue`).
    var isOpen: Bool { fileHandle != nil }

    /// Finalize the current file (e.g. on disconnect or app teardown).
    func stop(_ reason: String) {
        queue.async { self.closeCurrentLocked(reason) }
    }

    // MARK: - Primitives (on `queue`)

    /// Open `fileName` (a `.bin.part` name produced by the subclass) inside `dirPath`, or the
    /// next second's name if a recording has it. `owner` is the account its first packet was
    /// accepted under: empty when nobody was signed in, nil when the subclass names the owner
    /// itself. Returns false when storage is low (guard engaged) or the open fails — the caller
    /// drops the frames.
    func openLocked(dirPath: String, fileName: String, startSec: Int64, nowMs: Int64, owner: String?) -> Bool {
        if fileHandle != nil { return true }

        let dir = URL(fileURLWithPath: dirPath, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        // Recover from a previous process that died mid-write: any leftover .bin.part
        // is a finalized-by-crash orphan — promote it to .bin so it becomes ingestable.
        if !recovered {
            recovered = true
            recoverStalePartFiles(dir)
        }

        if freeBytes(at: dir) < minFreeBytes {
            if !storageFull {
                NSLog("[\(tag)] storage low — pausing batch capture")
                setStorageFullFlag(true)
                storageFull = true
            }
            return false
        }
        if storageFull {
            storageFull = false
            setStorageFullFlag(false)
        }

        let audio = unusedAudio(dir.appendingPathComponent(fileName).deletingPathExtension())
        let url = audio.appendingPathExtension(partSuffix)
        NativeRecordingOwner.write(audio, uid: owner)
        guard (try? Data().write(to: url, options: .withoutOverwriting)) != nil,
              let fh = try? FileHandle(forWritingTo: url) else {
            NSLog("[\(tag)] open failed for \(url.lastPathComponent)")
            removeRecordingSidecars(forPartURL: url)
            return false
        }
        fileHandle = fh
        currentURL = url
        currentOwner = owner
        currentStartSec = startSec
        currentBytes = 0
        currentFrames = 0
        lastFsyncMs = nowMs
        onOpenedLocked(url)
        NSLog("[\(tag)] opened \(url.lastPathComponent)")
        return true
    }

    /// `audio`, or the next second nobody used: a finished, unfinished or stamped recording keeps its name.
    private func unusedAudio(_ audio: URL) -> URL {
        var audio = audio
        while [audio, audio.appendingPathExtension(partSuffix), NativeRecordingOwner.stamp(audio)]
            .contains(where: { FileManager.default.fileExists(atPath: $0.path) }) {
            var parts = audio.deletingPathExtension().lastPathComponent.components(separatedBy: "_")
            guard let second = parts.popLast().flatMap(Int64.init) else { break }
            audio = audio.deletingLastPathComponent()
                .appendingPathComponent((parts + ["\(second + 1)"]).joined(separator: "_") + ".bin")
        }
        return audio
    }

    /// Give a complete part its final name, never that of a finished recording.
    private func publish(_ part: URL) throws -> URL {
        var audio = part.deletingPathExtension() // strip ".part" -> "....bin"
        if FileManager.default.fileExists(atPath: audio.path) { audio = unusedAudio(audio) }
        try FileManager.default.moveItem(at: part, to: audio)
        return audio
    }

    /// The next account's audio never joins an open file. A sign-out alone leaves the file to its owner.
    /// `uid` is the account the next packet was accepted under.
    func closeIfAccountChangedLocked(_ uid: String?) {
        if isOpen, let uid, !uid.isEmpty, uid != currentOwner { closeCurrentLocked("account_changed") }
    }

    /// Append frames with the length-prefixed layout. On failure the current file is
    /// finalized (what was written so far stays durable) and false is returned.
    func writeFramesLocked(_ frames: [Data]) -> Bool {
        guard let fh = fileHandle else { return false }
        do {
            for frame in frames {
                var len = UInt32(frame.count).littleEndian
                // Keep the existing per-frame commit boundary while issuing one
                // write for bytes already available. Never buffer across callbacks.
                var record = Data(capacity: 4 + frame.count)
                withUnsafeBytes(of: &len) { record.append(contentsOf: $0) }
                record.append(frame)
                try writeData(fh, record)
                currentBytes += Int64(4 + frame.count)
                currentFrames += 1
            }
            return true
        } catch {
            NSLog("[\(tag)] write failed: \(error)")
            try? fh.truncate(atOffset: UInt64(currentBytes)) // drop a torn frame tail
            closeCurrentLocked("write_error")
            return false
        }
    }

    func maybeFsyncLocked(nowMs: Int64) {
        if nowMs - lastFsyncMs >= fsyncIntervalMs {
            fsyncLocked()
            lastFsyncMs = nowMs
        }
    }

    @discardableResult
    func fsyncLocked() -> Bool {
        guard let fh = fileHandle else { return true }
        do {
            try fh.synchronize()
            return true
        } catch {
            NSLog("[\(tag)] fsync failed: \(error)")
            return false
        }
    }

    func consumeCloseSyncFailureLocked() -> Bool {
        let failed = closeSyncFailed
        closeSyncFailed = false
        return failed
    }

    func closeCurrentLocked(_ reason: String) {
        if let fh = fileHandle {
            // A stamp that could not be written when the file opened gets a second try.
            if let part = currentURL, currentBytes > 0 {
                NativeRecordingOwner.write(part.deletingPathExtension(), uid: currentOwner)
            }
            var synced = true
            do {
                try fh.synchronize()
            } catch {
                synced = false
            }
            try? fh.close()
            if let part = currentURL {
                if currentBytes > 0, synced {
                    // Atomically promote .bin.part -> .bin so it becomes ingestable.
                    do {
                        let finalURL = try publish(part)
                        NSLog("[\(tag)] finalized \(finalURL.lastPathComponent) (\(currentFrames) frames, \(currentBytes) bytes, reason=\(reason))")
                        onFinalizedLocked(finalURL, reason: reason)
                    } catch {
                        NSLog("[\(tag)] finalize failed: \(error)")
                    }
                } else if currentBytes > 0 {
                    // Durability unconfirmed — hold the ACK barrier and leave the
                    // .part for stale-part recovery instead of publishing it.
                    closeSyncFailed = true
                    NSLog("[\(tag)] close fsync failed — leaving \(part.lastPathComponent) unfinalized")
                } else {
                    try? FileManager.default.removeItem(at: part) // nothing written — drop the placeholder
                    removeRecordingSidecars(forPartURL: part)
                }
            }
            fileHandle = nil
            currentURL = nil
            currentOwner = nil
            currentStartSec = 0
            currentBytes = 0
            currentFrames = 0
        }
        onClosedLocked()
    }

    /// Hook for subclasses to reset their gap/session tracking when a file closes.
    func onClosedLocked() {}

    /// Hook for recording-owned metadata that must be copied beside a new file.
    func onOpenedLocked(_ partURL: URL) {}

    /// Extract the validated geolocation object from a native Flutter preference.
    /// Every native sink uses this shared bound and JSON-shape check before
    /// creating a private sidecar.
    func recordingGeolocationJSON(fromDefaultsKey key: String) -> String? {
        guard let raw = UserDefaults.standard.string(forKey: key),
              let data = raw.data(using: .utf8),
              !data.isEmpty,
              data.count <= 4_096,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let geolocation = json["geolocation"],
              let geolocationData = try? SafeJSON.data(withJSONObject: geolocation) else { return nil }
        return String(data: geolocationData, encoding: .utf8)
    }

    /// Persist a bounded recording-owned location snapshot beside the audio file.
    /// The sidecar is written atomically so a native crash cannot leave a partial
    /// JSON file for the Dart scanner to ingest. True confirms a saved/existing
    /// snapshot; false lets callers retry missing metadata or a failed write.
    /// The existing-snapshot check deliberately runs before input validation: a
    /// reopened recording keeps its original location even when the current
    /// preference is missing or has become invalid.
    @discardableResult
    func persistRecordingGeolocationSidecar(rawGeolocation: String?, audioURL: URL) -> Bool {
        let sidecarURL = URL(fileURLWithPath: audioURL.path + ".geolocation.json")
        // A same-name part file can be reopened after a native restart. Its
        // location belongs to that recording, so never replace an existing
        // snapshot with the next session's config.
        if FileManager.default.fileExists(atPath: sidecarURL.path) { return true }
        guard let rawGeolocation,
              let data = rawGeolocation.data(using: .utf8),
              !data.isEmpty,
              data.count <= 4_096,
              (try? JSONSerialization.jsonObject(with: data)) is [String: Any] else { return false }
        do {
            try data.write(to: sidecarURL, options: .atomic)
            return true
        } catch {
            // Location is optional: never interrupt or discard audio capture.
            NSLog("[\(tag)] failed to persist bounded recording location sidecar: \(type(of: error))")
            return false
        }
    }

    /// Notify Dart that a file finalized, so the recordings list rescans without
    /// waiting for a BLE disconnect.
    func onFinalizedLocked(_ file: URL, reason: String) {
        let fileName = file.lastPathComponent
        DispatchQueue.main.async {
            OmiBleManager.shared.flutterApi?.onBatchRecordingFinalized(fileName: fileName) { _ in }
        }
    }

    // MARK: - Crash recovery

    /// Publish what an earlier process left unfinished: after offline capture is turned off there may
    /// be no next file to do it. The Dart intake judges a recording that names no owner.
    func recoverInterrupted(in dir: URL) {
        queue.async {
            guard !self.recovered, !self.isOpen, FileManager.default.fileExists(atPath: dir.path) else { return }
            self.recoverStalePartFiles(dir)
        }
    }

    /// Promote any leftover `*.bin.part` from a previous (crashed) process to `.bin`
    /// so finalized-by-crash recordings are not lost. Empty placeholders are deleted.
    /// The bytes stay as they are: readers skip a torn last frame. A file that cannot be read now stays
    /// for a later pass.
    private func recoverStalePartFiles(_ dir: URL) {
        guard let items = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) else { return }
        for url in items {
            let name = url.lastPathComponent
            guard (name.hasPrefix(recoveryPrefix) || (recoveryPrefix == "audio_omibatch_" && name.hasPrefix("audio_omibatchoverflow_"))), name.hasSuffix(".bin.\(partSuffix)") else { continue }
            guard let file = try? FileHandle(forReadingFrom: url), let size = try? file.seekToEnd() else {
                NSLog("[\(tag)] batch recovery postponed for \(name)")
                continue
            }
            try? file.close()
            if size > 0 {
                guard let audio = try? publish(url) else { continue }
                NSLog("[\(tag)] recovered stale batch file -> \(audio.lastPathComponent)")
            } else {
                try? FileManager.default.removeItem(at: url)
                removeRecordingSidecars(forPartURL: url)
            }
        }
    }

    private func removeRecordingSidecars(forPartURL partURL: URL) {
        let audioURL = partURL.deletingPathExtension()
        guard !FileManager.default.fileExists(atPath: audioURL.path) else { return }
        try? FileManager.default.removeItem(at: NativeRecordingOwner.stamp(audioURL))
        let sidecarURL = URL(fileURLWithPath: audioURL.path + ".geolocation.json")
        try? FileManager.default.removeItem(at: sidecarURL)
        try? FileManager.default.removeItem(at: URL(fileURLWithPath: sidecarURL.path + ".part"))
    }

    // MARK: - Helpers

    private func freeBytes(at dir: URL) -> Int64 {
        OmiFreeDiskSpace.bytes(at: dir) ?? Int64.max
    }

    private func setStorageFullFlag(_ full: Bool) {
        try? SafeDefaults.store(.bool(full), forKey: "flutter.batchStorageFull")
    }
}
