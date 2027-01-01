import CoreBluetooth
import Foundation

/// Pure decisions for connection recovery and GATT authentication failures.
enum OmiBleConnectionPolicy {
    static func savedRetryAllowed(saved: Bool, everConnected: Bool, manual: Bool, pairingLost: Bool) -> Bool {
        (saved || everConnected) && !manual && !pairingLost
    }

    static func savedRetryDelay(attempt: Int) -> TimeInterval {
        min(60, pow(2, Double(min(max(attempt - 1, 0), 6))))
    }

    static let savedScanWindow: TimeInterval = 5
    static let savedScanRest: TimeInterval = 55

    enum ReadyRecoveryAction: Equatable {
        case connect
        case replayReady
        case hydrateReady
        case awaitDiscovery
        case discoverServices
        case awaitCaptureReset
    }

    enum DiscoveryFailureAction: Equatable {
        case ignore
        case retry
        case fail
    }

    /// A later explicit request may retry discovery if CoreBluetooth never calls back.
    static let discoveryRetryAfter: TimeInterval = 15

    static func discoveryIsActive(startedAt: TimeInterval?, now: TimeInterval) -> Bool {
        guard let startedAt else { return false }
        return now - startedAt < discoveryRetryAfter
    }

    /// A Dart connection request can arrive after CoreBluetooth restored a link.
    /// Reuse completed GATT discovery when possible; otherwise do one discovery
    /// for this request instead of starting another physical connection.
    static func readyRecoveryAction(
        peripheralState: CBPeripheralState,
        nativeReady: Bool,
        hasCompleteServices: Bool,
        discoveryInFlight: Bool,
        captureResetInProgress: Bool = false
    ) -> ReadyRecoveryAction {
        if captureResetInProgress { return .awaitCaptureReset }
        guard peripheralState == .connected else { return .connect }
        if hasCompleteServices { return nativeReady ? .replayReady : .hydrateReady }
        return discoveryInFlight ? .awaitDiscovery : .discoverServices
    }

    static func captureResetCanConnect(disconnectObserved: Bool, alreadyReconnected: Bool,
                                       authorized: Bool, pairingLost: Bool) -> Bool {
        disconnectObserved && !alreadyReconnected && authorized && !pairingLost
    }

    static func captureResetReady(disconnectObserved: Bool, freshConnection: Bool, source: String) -> Bool {
        disconnectObserved && freshConnection && source == "discovery"
    }

    static func discoveryFailureAction(
        peripheralState: CBPeripheralState,
        nativeReady: Bool,
        requestPending: Bool,
        retries: Int
    ) -> DiscoveryFailureAction {
        guard peripheralState == .connected, !nativeReady, requestPending else { return .ignore }
        return retries == 0 ? .retry : .fail
    }

    static func requiresPairingRecovery(_ error: Error?) -> Bool {
        guard let error else { return false }
        let nsError = error as NSError
        guard nsError.domain == CBATTErrorDomain else { return false }
        return nsError.code == CBATTError.insufficientAuthentication.rawValue
            || nsError.code == CBATTError.insufficientAuthorization.rawValue
            || nsError.code == CBATTError.insufficientEncryptionKeySize.rawValue
            || nsError.code == CBATTError.insufficientEncryption.rawValue
    }
}

/// At most seven distinct intermediate states plus the connected outcome per outage.
struct OmiSavedReconnectTelemetry {
    private var reported: Set<String> = []
    mutating func admit(_ result: String) -> Bool {
        guard !reported.contains(result), reported.count < 7 || result == "connected" else { return false }
        reported.insert(result)
        return true
    }
}

/// Spaces the connects of one peripheral after a failure, whoever holds the wait.
///
/// A wait normally goes to the OS as a connect start delay, which survives app suspension. If iOS fails
/// such a request at once instead of waiting, repeating it only fails again: from then on the app holds
/// the wait for that peripheral and sends a connect without a delay. Learned per process.
struct OmiConnectPacing {
    /// The shortest time between a connect that failed and the next one. Equal to the first step of
    /// `savedRetryDelay`, so it adds nothing to a retry that already backs off.
    static let floor: TimeInterval = 1
    /// iOS lets an app it woke for Bluetooth run for about ten seconds; a longer backoff held by the
    /// app would freeze with it and leave no request with the OS.
    static let appHeldLimit: TimeInterval = 8
    /// Undelayed wakes sent for a pendant Dart keeps missing, if iOS refuses the delayed ones. Each can
    /// connect at once and costs up to `OmiHeadlessAdoptionHold.limit` of runtime, so they are few.
    static let undelayedWakeLimit = 3

    private(set) var refusesDelay: Set<String> = []
    /// When the outstanding request may start; the earliest one if several overlap.
    private var startsAt: [String: TimeInterval] = [:]
    private var lastUndelayed: [String: TimeInterval] = [:]
    private var notBefore: [String: TimeInterval] = [:]
    private var undelayedWakes: [String: Int] = [:]

    /// The start delay iOS is asked for. It must be sent as an integer: bluetoothd logs "XPC object is not
    /// an integer" for a Double, even 2.0, and iOS fails the connect at once. Rounded up, so never early.
    static func wholeSeconds(_ delay: TimeInterval) -> Int { Int(max(0, delay).rounded(.up)) }

    mutating func submitted(_ uuid: String, startDelay: TimeInterval, now: TimeInterval) {
        startsAt[uuid] = min(startsAt[uuid] ?? .infinity, now + startDelay)
        if startDelay <= 0 { lastUndelayed[uuid] = now }
    }

    /// The outstanding request ended without a failure: it connected or the link went down.
    mutating func settled(_ uuid: String) {
        startsAt.removeValue(forKey: uuid)
        lastUndelayed.removeValue(forKey: uuid)
        notBefore.removeValue(forKey: uuid)
    }

    /// True when this failure is the first to show that the peripheral's delayed connects are refused:
    /// the request ended with an error before it was due to start. Any other error than "invalid
    /// parameters" must be early by more than a second, because iOS may start a delay slightly early.
    mutating func failed(_ uuid: String, error: Error?, now: TimeInterval) -> Bool {
        if let sent = lastUndelayed.removeValue(forKey: uuid) { notBefore[uuid] = sent + Self.floor }
        guard let start = startsAt.removeValue(forKey: uuid), let error,
              start - now > ((error as? CBError)?.code == .invalidParameters ? 0 : 1) else { return false }
        return refusesDelay.insert(uuid).inserted
    }

    func floorRemaining(_ uuid: String, now: TimeInterval) -> TimeInterval {
        max(0, (notBefore[uuid] ?? 0) - now)
    }

    enum UndelayedWake: Equatable { case send, pending, wait(TimeInterval), spent }

    /// What to do about a wake whose delay iOS refuses: a suspended app cannot keep the time itself, so
    /// a connect without a delay is left with the OS while any are left.
    func undelayedWake(_ uuid: String, now: TimeInterval) -> UndelayedWake {
        if let start = startsAt[uuid], start <= now { return .pending }
        guard undelayedWakes[uuid, default: 0] < Self.undelayedWakeLimit else { return .spent }
        let floor = floorRemaining(uuid, now: now)
        return floor > 0 ? .wait(floor) : .send
    }

    mutating func sentUndelayedWake(_ uuid: String) { undelayedWakes[uuid, default: 0] += 1 }

    /// Dart manages the pendant again.
    mutating func adopted(_ uuid: String) { undelayedWakes.removeValue(forKey: uuid) }

    /// The backoff after a failed connect, shortened when the app has to hold it.
    func retryDelay(_ uuid: String, attempt: Int) -> TimeInterval {
        let delay = OmiBleConnectionPolicy.savedRetryDelay(attempt: attempt)
        return refusesDelay.contains(uuid) ? min(Self.appHeldLimit, delay) : delay
    }

    mutating func forget(_ uuid: String) {
        settled(uuid)
        adopted(uuid)
        refusesDelay.remove(uuid)
    }
}

/// CoreBluetooth relaunches the app in the background and iOS suspends it again
/// within seconds, before Dart has started and asked for the saved pendant.
/// Tracks which restored pendants still wait for Dart so the manager can hold
/// one background task across that gap.
///
/// A pendant Dart misses within the limit is owed a wake: iOS reports no Bluetooth
/// state to a background launch it did not start for Bluetooth, so a connect request
/// left with the OS is the only thing that brings the app back before the user does.
struct OmiHeadlessAdoptionHold {
    /// Shorter than the background-task allowance, so the hold ends itself.
    static let limit: TimeInterval = 25
    private(set) var waiting: Set<String> = []
    private var wakes: [String: (attempt: Int, at: TimeInterval)] = [:]

    /// Each wake costs one connection and up to `limit` of runtime: 1, 2, 4, 8, then 15 minutes.
    static func wakeDelay(attempt: Int) -> TimeInterval {
        min(900, 60 * pow(2, Double(min(max(attempt - 1, 0), 4))))
    }

    func owesWake(_ uuid: String) -> Bool { wakes[uuid] != nil }

    /// Seconds until the owed wake may connect; nil when none is owed or Dart still has time.
    func wakeRemaining(_ uuid: String, now: TimeInterval) -> TimeInterval? {
        guard !waiting.contains(uuid), let wake = wakes[uuid] else { return nil }
        return max(0, wake.at - now)
    }

    /// True when the first pendant starts waiting: take the task.
    mutating func wait(_ uuid: String) -> Bool {
        waiting.insert(uuid).inserted && waiting.count == 1
    }

    /// True when Dart manages the last waiting pendant: release the task.
    mutating func adopted(_ uuid: String) -> Bool {
        wakes.removeValue(forKey: uuid)
        return waiting.remove(uuid) != nil && waiting.isEmpty
    }

    /// The pendants Dart never managed within the limit; non-empty means release the task.
    mutating func expire(now: TimeInterval) -> Set<String> {
        defer { waiting.removeAll() }
        for uuid in waiting {
            let attempt = (wakes[uuid]?.attempt ?? 0) + 1
            wakes[uuid] = (attempt, now + Self.wakeDelay(attempt: attempt))
        }
        return waiting
    }
}

/// Native reconnect intent must be available before the Flutter engine starts.
/// Capture authorization and recovery budgets deliberately do not enter this policy.
struct OmiSavedReconnectIntent {
    private static let savedKey = "ble_saved_reconnect_targets"
    private static let blockedKey = "ble_manual_reconnect_blocks"
    private(set) var saved: Set<String>
    private(set) var blocked: Set<String>
    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        saved = Set(defaults.stringArray(forKey: Self.savedKey) ?? [])
        blocked = Set(defaults.stringArray(forKey: Self.blockedKey) ?? [])
    }

    mutating func configure(_ uuid: String, enabled: Bool) {
        if enabled { saved.insert(uuid) } else { saved.remove(uuid) }
        try? SafeDefaults.store(.array(saved.sorted().map { .string($0) }), forKey: Self.savedKey, in: defaults)
    }

    mutating func suppress(_ uuid: String) {
        blocked.insert(uuid)
        // Persist the block first: termination between writes cannot resurrect intent.
        try? SafeDefaults.store(.array(blocked.sorted().map { .string($0) }), forKey: Self.blockedKey, in: defaults)
        configure(uuid, enabled: false)
    }

    mutating func resume(_ uuid: String) {
        blocked.remove(uuid)
        try? SafeDefaults.store(.array(blocked.sorted().map { .string($0) }), forKey: Self.blockedKey, in: defaults)
    }

    /// Account deletion: no saved target or manual block outlives the account that set it. Saved
    /// targets go first, so a termination between writes cannot leave one armed and unblocked.
    /// Returns the targets that were saved.
    @discardableResult
    mutating func clearAll() -> Set<String> {
        let cleared = saved
        saved.removeAll()
        try? SafeDefaults.store(.array([]), forKey: Self.savedKey, in: defaults)
        blocked.removeAll()
        try? SafeDefaults.store(.array([]), forKey: Self.blockedKey, in: defaults)
        return cleared
    }

    /// A transport can be released by capture recovery. Only a prior explicit
    /// intent disarm turns that release into durable user suppression.
    mutating func releaseTransport(_ uuid: String) -> Bool {
        let keepReconnect = saved.contains(uuid) && !blocked.contains(uuid)
        if !keepReconnect { suppress(uuid) }
        return keepReconnect
    }

    /// Process teardown is not a user disconnect. Keep saved OS requests eligible
    /// for CoreBluetooth restoration; only unsaved/blocked owners are retired.
    func terminationTargets(_ known: Set<String>) -> Set<String> {
        known.subtracting(saved.subtracting(blocked))
    }

    enum Action { case waitForAdapter, suppressed, scan, connect, keepPending, connected }
    func action(_ uuid: String, poweredOn: Bool, state: CBPeripheralState?) -> Action {
        guard saved.contains(uuid), !blocked.contains(uuid) else { return .suppressed }
        guard poweredOn else { return .waitForAdapter }
        guard let state else { return .scan }
        switch state {
        case .connected: return .connected
        case .connecting, .disconnecting: return .keepPending
        case .disconnected: return .connect
        @unknown default: return .keepPending
        }
    }
}

/// Bee bracelets only. These choices follow a CoreBluetooth central that is known to keep a Bee
/// connected: a Bee holds one BLE link at a time, so an instant reconnect after a drop can collide with
/// another app still holding that link. Every other device keeps `OmiBleConnectionPolicy` unchanged.
enum OmiBeeLinkPolicy {
    static let serviceUuid = CBUUID(string: "03D5D5C4-A86C-11EE-9D89-8F2089A49E7E")
    /// The 16-bit form of the Bee service that a Bee may advertise instead of the 128-bit one.
    static let advertisedServiceUuid = CBUUID(string: "D5C4")
    static let controlCharacteristicUuid = CBUUID(string: "05E1F93C-D8D0-5ED8-DD88-379E4C1A3E3E")
    static let audioCharacteristicUuid = CBUUID(string: "B189A505-A86C-11EE-A5FB-8F2089A49E7E")
    private static let omiServiceUuid = CBUUID(string: "19B10000-E8F2-537E-4F6C-D104768A1214")

    /// The pause before a Bee reconnects after its link dropped or a connect failed.
    static let reconnectDelay: TimeInterval = 2

    /// Connect requests made straight from a drop or a failed connect, which hand the 2 s pause to the
    /// OS. The timer-driven retries ("saved_retry", "native_recovery") have already waited in the app,
    /// and every other source (a pick, manageDevice, a scan result, restoration) connects at once.
    private static let afterDropSources: Set<String> = ["unexpected_disconnect", "saved_retry_pending"]

    /// A Bee's connect start delay: a flat pause after a drop, never an exponential backoff.
    static func startDelay(source: String) -> TimeInterval {
        afterDropSources.contains(source) ? reconnectDelay : 0
    }

    /// The in-app wait before a non-saved peripheral's native recovery connect.
    static func recoveryDelay(bee: Bool) -> TimeInterval {
        bee ? reconnectDelay : 0.2
    }

    /// True when an advertisement or a GATT table carries the Bee service and not the Omi service.
    /// The name is never used here, so an Omi device whose name contains "bee" is never a Bee.
    static func isBee(services: [CBUUID]) -> Bool {
        !services.contains(omiServiceUuid)
            && (services.contains(serviceUuid) || services.contains(advertisedServiceUuid))
    }
}
