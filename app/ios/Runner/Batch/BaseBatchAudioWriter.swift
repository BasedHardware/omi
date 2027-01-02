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

/// Shared file mechanics for native batch (offline) capture sinks. Subclasses decide
/// *policy* — which frames to write, file naming, and when to rotate/finalize — while
/// this base owns the *mechanics* every sink must get right identically:
///
///  - length-prefixed frame layout: [4-byte LE uint32 frame_length][frame bytes] ...
///  - writing to a `.bin.part` file, atomically renamed to `.bin` on finalize so the
///    Dart scanner (which only ingests `*.bin`) never sees a half-written file
///  - periodic fsync for crash durability, plus an explicit fsync barrier
///  - stale `.bin.part` recovery after a crashed process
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
    private(set) var currentStartSec: Int64 = 0
    private(set) var currentBytes: Int64 = 0
    private(set) var currentFrames: Int64 = 0
    private var lastFsyncMs: Int64 = 0
    private var storageFull = false
    private var lastLoss: String?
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

    // A failure describes the missing interval, never a same-named, recoverable part.
    // Coalesce a continuous outage instead of writing a marker for every BLE packet.
    private func recordLoss(_ dir: URL, _ fileName: String, _ nowMs: Int64, diskFull: Bool) {
        let code = diskFull ? "disk_full" : "writer_open_failed"
        let owner = UserDefaults.standard.string(forKey: "flutter.uid") ?? ""
        let key = owner + ":" + code
        guard lastLoss != key else { return }
        let marker: [String: Any] = [
            "schema_version": 1, "state": "lost", "reason": diskFull ? "diskFull" : "fileMissing",
            "loss_code": code, "owner_uid": owner, "lost_at_ms": nowMs, "file_path": fileName
        ]
        do {
            let target = dir.appendingPathComponent(fileName + ".\(nowMs).lost.json")
            try SafeJSON.data(withJSONObject: marker).write(to: target, options: .atomic)
            lastLoss = key
        } catch {
            NSLog("[\(tag)] could not persist capture loss: \(code)")
        }
    }

    /// Open `fileName` (a `.bin.part` name produced by the subclass) inside `dirPath`
    /// for appending. Returns false when storage is low (guard engaged) or the open
    /// fails — the caller drops the frames.
    func openLocked(dirPath: String, fileName: String, startSec: Int64, nowMs: Int64) -> Bool {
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
            recordLoss(dir, fileName, nowMs, diskFull: true)
            return false
        }
        if storageFull {
            storageFull = false
            setStorageFullFlag(false)
        }

        let url = dir.appendingPathComponent(fileName)
        // Reserve a new cut exclusively. A stale part belongs to recovery.
        let fd = Darwin.open(url.path, O_WRONLY | O_CREAT | O_EXCL, S_IRUSR | S_IWUSR)
        guard fd >= 0 else {
            recordLoss(dir, fileName, nowMs, diskFull: errno == ENOSPC)
            NSLog("[\(tag)] open failed for \(fileName)")
            return false
        }
        lastLoss = nil
        fileHandle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        currentURL = url
        currentStartSec = startSec
        currentBytes = 0
        currentFrames = 0
        lastFsyncMs = nowMs
        onOpenedLocked(url)
        NSLog("[\(tag)] opened \(fileName)")
        return true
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
                    let finalURL = part.deletingPathExtension() // strip ".part" -> "....bin"
                    do {
                        try FileManager.default.moveItem(at: part, to: finalURL)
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
                    removeRecordingGeolocationSidecars(forPartURL: part)
                }
            }
            fileHandle = nil
            currentURL = nil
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

    /// Promote any leftover `*.bin.part` from a previous (crashed) process to `.bin`
    /// so finalized-by-crash recordings are not lost. Empty placeholders are deleted.
    private func recoverStalePartFiles(_ dir: URL) {
        guard let items = try? FileManager.default.contentsOfDirectory(
            at: dir, includingPropertiesForKeys: [.fileSizeKey]
        ) else { return }
        for url in items {
            let name = url.lastPathComponent
            guard (name.hasPrefix(recoveryPrefix) || (recoveryPrefix == "audio_omibatch_" && name.hasPrefix("audio_omibatchoverflow_"))), name.hasSuffix(".bin.\(partSuffix)") else { continue }
            guard let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize else { continue }
            if size > 0 {
                let finalURL = url.deletingPathExtension()
                guard (try? FileManager.default.moveItem(at: url, to: finalURL)) != nil else { continue }
                NSLog("[\(tag)] recovered stale batch file -> \(finalURL.lastPathComponent)")
            } else {
                try? FileManager.default.removeItem(at: url)
                removeRecordingGeolocationSidecars(forPartURL: url)
            }
        }
    }

    private func removeRecordingGeolocationSidecars(forPartURL partURL: URL) {
        let audioURL = partURL.deletingPathExtension()
        guard !FileManager.default.fileExists(atPath: audioURL.path) else { return }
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
