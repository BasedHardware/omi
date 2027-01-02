import Foundation

/// One native ingress owner per pendant. All callbacks run on the BLE/main queue.
final class OmiBleCaptureSession {
    /// Dart hides "listening" when a flowing lease passes `evidenceLifetime` (30 s), and the Live
    /// Activity is on the lock screen. A parked link renews inside that, and otherwise stays quiet.
    static let parkedRenewal: TimeInterval = 20
    let health: OmiCaptureHealth
    private let now: () -> TimeInterval
    private let permitted: () -> Bool
    private let linkAvailable: () -> Bool
    private let parked: () -> Bool
    private let repair: (@escaping (Bool) -> Void) -> Void
    private let reconnect: (@escaping (Bool) -> Void) -> Void
    private let publish: ([String: Any]) -> Void
    private var timer: Timer?
    private var active = false
    private var revision = 0
    private var lastPublishedAt: TimeInterval = 0
    private var lastPhase: OmiCaptureHealth.Phase = .inactive
    private var lastState: NSDictionary?
    private var lastEvidence: TimeInterval?
    var isAuthorized: Bool { active && permitted() }

    init(
        health: OmiCaptureHealth,
        now: @escaping () -> TimeInterval = { Date().timeIntervalSince1970 },
        permitted: @escaping () -> Bool,
        linkAvailable: @escaping () -> Bool = { true },
        parked: @escaping () -> Bool = { false },
        repair: @escaping (@escaping (Bool) -> Void) -> Void,
        reconnect: @escaping (@escaping (Bool) -> Void) -> Void,
        publish: @escaping ([String: Any]) -> Void
    ) {
        self.health = health
        self.now = now
        self.permitted = permitted
        self.linkAvailable = linkAvailable
        self.parked = parked
        self.repair = repair
        self.reconnect = reconnect
        self.publish = publish
    }

    func authorize(_ active: Bool) {
        if self.active != active { revision += 1 }
        self.active = active
        health.authorize(active && permitted(), now: now())
        if !active {
            timer?.invalidate()
            timer = nil
        } else if timer == nil {
            let timer = Timer.scheduledTimer(
                withTimeInterval: 5.0, repeats: true
            ) { [weak self] _ in self?.tick() }
            timer.tolerance = 1.0
            self.timer = timer
        }
        emit()
    }

    @discardableResult
    func ready(fresh: Bool, recovery: OmiCaptureReconnect? = nil) -> Bool {
        let finished = recovery?.stage == .finished
        if finished && recovery?.adoptLateConnection(fresh: fresh) != true {
            emit()
            return false
        }
        health.ready(fresh: fresh, now: now())
        emit()
        return finished
    }

    func subscribed(_ confirmed: Bool) {
        health.subscribed(confirmed, now: now())
        emit()
    }

    func audio() {
        guard active && permitted() else { return }
        health.audio(now: now())
        if health.phase != lastPhase || now() - lastPublishedAt >= (parked() ? Self.parkedRenewal : 5) { emit() }
    }

    func disconnected(recovering: Bool) {
        health.disconnected(recovering: recovering, now: now())
        emit()
    }

    func reconnectTransaction(connected: @escaping () -> Bool, connect: @escaping () -> Void,
                              reportLink: @escaping (Bool) -> Void,
                              completion: @escaping (Bool) -> Void) -> OmiCaptureReconnect {
        OmiCaptureReconnect(connected: connected, authorized: { [weak self] in self?.isAuthorized == true },
            connect: connect, reconcile: { [weak self] connected, recovering in
                // Dart invalidates ingress on link callbacks. Publish reconciled
                // health afterwards so a terminal failure remains visible.
                reportLink(connected)
                if !connected { self?.disconnected(recovering: recovering) }
            }, completion: completion)
    }

    func tick() {
        health.authorize(active && permitted(), now: now())
        guard linkAvailable() else { emit(); return }
        let token = revision
        let action = health.tick(now: now())
        emit()
        switch action {
        case .repairSubscription:
            repair { [weak self] success in
                guard let self, self.revision == token, self.active && self.permitted() else { return }
                self.health.repairCompleted(success: success, now: self.now())
                self.emit()
            }
        case .reconnect:
            reconnect { [weak self] success in
                guard let self, self.revision == token, self.active && self.permitted() else { return }
                self.health.reconnectCompleted(success: success, now: self.now())
                if !success {
                    switch OmiCaptureHealth.Policy.exhaustion {
                    case .keepLink: break // No deliberate disconnect to force firmware flash storage.
                    }
                }
                self.emit()
            }
        case nil: break
        }
    }

    func emit() {
        let time = now()
        let snapshot = health.snapshot(now: time)
        let clocks = ["observed_at_ms", "last_audio_at_ms", "valid_until_ms"]
        let state = snapshot.filter { !clocks.contains($0.key) } as NSDictionary
        if parked(), state == lastState,
           health.phase != .flowing || health.lastAudioAt == lastEvidence
            || time - lastPublishedAt < Self.parkedRenewal { return }
        lastPublishedAt = time
        lastPhase = health.phase
        lastState = state
        lastEvidence = health.lastAudioAt
        publish(snapshot)
    }

    deinit { timer?.invalidate() }
}

/// The budget write is synchronous and atomic, before any recovery side effect.
/// Unlike a cached preference, a failed write can refuse the radio operation.
enum OmiCaptureHealthStore {
    static func url(_ uuid: String, directory: URL? = nil) -> URL? {
        guard let root = directory ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first,
              UUID(uuidString: uuid) != nil else { return nil }
        return root.appendingPathComponent("capture-health").appendingPathComponent(uuid + ".json")
    }

    static func load(_ uuid: String, directory: URL? = nil) -> OmiCaptureHealth.Record {
        guard let url = url(uuid, directory: directory) else { return .init(spent: true, reconnectSpent: true, attemptedAt: Date().timeIntervalSince1970, outcome: "budget_unreadable") }
        do {
            let data = try Data(contentsOf: url)
            return try JSONDecoder().decode(OmiCaptureHealth.Record.self, from: data)
        } catch let error as NSError where error.domain == NSCocoaErrorDomain && error.code == NSFileReadNoSuchFileError {
            return .init()
        } catch {
            // An unreadable budget must not buy another radio operation.
            let record = OmiCaptureHealth.Record(spent: true, reconnectSpent: true,
                attemptedAt: Date().timeIntervalSince1970, outcome: "budget_unreadable")
            _ = save(record, uuid: uuid, directory: directory)
            return record
        }
    }

    static func save(_ record: OmiCaptureHealth.Record, uuid: String, directory: URL? = nil) -> Bool {
        guard let url = url(uuid, directory: directory) else { return false }
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(record).write(to: url, options: .atomic)
            return true
        } catch { return false }
    }
}

/// Owns the reset transaction, including late callbacks after cancellation.
/// The manager supplies radio effects; tests drive these same transition points.
final class OmiCaptureReconnect {
    // CoreBluetooth can reuse a peripheral across connections. An old down
    // callback must not clean up a replacement that is already connected.
    static func acceptsDownCallback(currentOwner: Bool, connected: Bool) -> Bool {
        currentOwner && !connected
    }

    enum Stage { case disconnecting, connecting, subscribing, finished }
    let token = UUID()
    private(set) var stage: Stage = .disconnecting
    private(set) var disconnected = false
    private var completion: ((Bool) -> Void)?
    private let connected: () -> Bool
    private let authorized: () -> Bool
    private let connect: () -> Void
    private let reconcile: (Bool, Bool) -> Void
    private(set) var result: Bool?
    private var resumeCompletion: ((Bool) -> Void)?
    private var resumeRevision = 0

    init(connected: @escaping () -> Bool, authorized: @escaping () -> Bool,
         connect: @escaping () -> Void, reconcile: @escaping (Bool, Bool) -> Void,
         completion: @escaping (Bool) -> Void) {
        self.connected = connected
        self.authorized = authorized
        self.connect = connect
        self.reconcile = reconcile
        self.completion = completion
    }

    func didDisconnect(pairingLost: Bool) {
        let mayConnect = stage == .disconnecting && authorized() && !pairingLost
        disconnected = true
        // Link truth is delivered independently from capture intent.
        reconcile(false, stage != .finished)
        guard mayConnect else { finish(false); return }
        stage = .connecting
        connect()
    }

    func ready(fresh: Bool, subscribe: (@escaping (Bool) -> Void) -> Void) {
        guard stage == .connecting, disconnected, fresh else { return }
        guard authorized() else { finish(false); return }
        stage = .subscribing
        subscribe { [weak self] success in
            guard let self, self.stage == .subscribing else { return }
            self.finish(success && self.authorized())
        }
    }

    func adoptLateConnection(fresh: Bool) -> Bool {
        guard stage == .finished, disconnected, fresh, connected() else { return false }
        // Adopt physical success without rewriting the timed-out result or
        // running a pending Resume's connect effect a second time.
        resumeCompletion = nil
        resumeRevision += 1
        return true
    }

    func finish(_ success: Bool) {
        guard stage != .finished else { reconcile(connected(), false); return }
        stage = .finished
        result = success
        reconcile(connected(), false)
        let done = completion
        completion = nil
        done?(success)
    }
    // Explicit Resume may wait for the old cancellation callback, but only once
    // per request and for a bounded interval. Timeout keeps the tombstone so a
    // late callback cannot buy an automatic reconnect.
    func requestResume(settled: Bool, schedule: (TimeInterval, @escaping () -> Void) -> Void,
                       completion: @escaping (Bool) -> Void) {
        guard stage == .finished, resumeCompletion == nil else { return }
        resumeCompletion = completion
        resumeRevision += 1
        let revision = resumeRevision
        if settled { settleResume(true); return }
        schedule(OmiCaptureHealth.Policy.operationTimeout) { [weak self] in
            guard let self, self.resumeRevision == revision else { return }
            self.settleResume(false)
        }
    }

    func settleResume(_ settled: Bool) {
        let done = resumeCompletion
        resumeCompletion = nil
        done?(settled)
    }
}

/// Only observed storage notifications defer recovery. There is no engine-owned
/// lease to strand: reads, writes and STOP cannot extend this monotonic window.
final class OmiCaptureStorageProgress {
    static let window: TimeInterval = 30
    static let characteristic = "30295781-4301-eabd-2904-2849adfeae43"
    private var lastDataAt: [String: TimeInterval] = [:]

    func received(_ uuid: String, characteristic: String, now: TimeInterval) {
        guard characteristic.lowercased() == Self.characteristic else { return }
        lastDataAt[uuid] = now
    }

    func isActive(_ uuid: String, now: TimeInterval) -> Bool {
        guard let last = lastDataAt[uuid] else { return false }
        return now - last < Self.window
    }
}

/// A pendant voice question asked while no Flutter engine runs. After iOS ends the app, CoreBluetooth
/// relaunches it in the background with no scene, so Dart cannot hear the tap. Native acknowledges
/// the tap, keeps the question's audio like Dart's voice session (headerless frames, second tap or
/// 15 s ends it) and saves it for Dart, which sends it once an engine runs.
struct OmiPendingVoiceQuestion {
    static let maxSeconds: TimeInterval = 15
    static let directoryName = "pendant-voice-pending"
    private static let headerSize = 3
    // 15 s of 10 ms codec frames, with room for retransmits.
    private static let maxFrames = 2000

    let ownerUid: String
    let peripheralUuid: String
    let startedAt: Date
    private(set) var frames: [Data] = []

    /// `ownerUid`: the account signed in at the first tap. Dart sends the question only for it.
    init(ownerUid: String, peripheralUuid: String, startedAt: Date) {
        self.ownerUid = ownerUid
        self.peripheralUuid = peripheralUuid
        self.startedAt = startedAt
    }

    /// Firmware button payload: little-endian UInt32 state, 1 = single tap, 2 = double tap.
    static func isSingleTap(_ value: Data) -> Bool { value.starts(with: [1, 0, 0, 0]) }
    static func isDoubleTap(_ value: Data) -> Bool { value.starts(with: [2, 0, 0, 0]) }

    mutating func append(packet: Data) {
        guard packet.count > Self.headerSize, frames.count < Self.maxFrames else { return }
        frames.append(packet.subdata(in: packet.startIndex + Self.headerSize..<packet.endIndex))
    }

    /// The file Dart reads, or nil when no audio arrived.
    func encoded() -> Data? {
        guard !frames.isEmpty else { return nil }
        return try? SafeJSON.data(withJSONObject: [
            "version": 1,
            "owner_uid": ownerUid,
            "peripheral_uuid": peripheralUuid,
            "created_at_ms": CheckedIntegerConversion.epochMs(startedAt),
            "frames": frames.map { $0.base64EncodedString() },
        ])
    }

    static func directory(_ files: FileManager = .default) -> URL? {
        files.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
            .appendingPathComponent(directoryName, isDirectory: true)
    }

    /// Writes the question for Dart. False when it has no audio or the write fails.
    func save(in directory: URL?) -> Bool {
        guard let directory, let data = encoded() else { return false }
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let name = "\(CheckedIntegerConversion.epochMs(startedAt))-\(UUID().uuidString).json"
            try data.write(to: directory.appendingPathComponent(name), options: .atomic)
            return true
        } catch {
            return false
        }
    }
}

/// Mirrors Dart's `PendantButtonMapping` for background BLE taps while no Flutter engine runs.
struct OmiPendantButtonMapping: Equatable {
    static let endConversation = 0
    static let muteUnmute = 1
    static let starConversation = 2
    static let askOmi = 3
    static let none = 4

    let singleTap: Int
    let doubleTap: Int

    static func resolve(enabled: Bool, singleTapCode: Int?, doubleTapCode: Int?) -> OmiPendantButtonMapping {
        guard enabled else { return OmiPendantButtonMapping(singleTap: none, doubleTap: none) }
        let resolvedDouble = doubleTapCode.flatMap { isKnownAction($0) ? $0 : nil } ?? endConversation
        if let singleTapCode {
            let resolvedSingle = isKnownAction(singleTapCode) ? singleTapCode : askOmi
            return OmiPendantButtonMapping(singleTap: resolvedSingle, doubleTap: resolvedDouble)
        }
        if resolvedDouble == askOmi {
            return OmiPendantButtonMapping(singleTap: none, doubleTap: askOmi)
        }
        return OmiPendantButtonMapping(singleTap: askOmi, doubleTap: resolvedDouble)
    }

    static func fromUserDefaults(_ defaults: UserDefaults = .standard) -> OmiPendantButtonMapping {
        let enabled = defaults.object(forKey: "flutter.omiButtonActionsEnabled") as? Bool ?? true
        return resolve(
            enabled: enabled,
            singleTapCode: storedInt(defaults, forKey: "flutter.singleTapAction"),
            doubleTapCode: storedInt(defaults, forKey: "flutter.doubleTapAction")
        )
    }

    func isAskTrigger(_ value: Data) -> Bool {
        if OmiPendingVoiceQuestion.isSingleTap(value) { return singleTap == Self.askOmi }
        if OmiPendingVoiceQuestion.isDoubleTap(value) { return doubleTap == Self.askOmi }
        return false
    }

    private static func isKnownAction(_ code: Int) -> Bool {
        (endConversation...none).contains(code)
    }

    private static func storedInt(_ defaults: UserDefaults, forKey key: String) -> Int? {
        guard let value = defaults.object(forKey: key), !(value is Bool) else { return nil }
        return (value as? NSNumber)?.intValue
    }
}
